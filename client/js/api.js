/**
 * api.js
 * Plain HTTP requests for everything that is NOT sending/receiving a chat
 * message: register, login, user list, groups, and "missed messages".
 * (Sending and receiving go through protocol.js, Fatema's part.)
 *
 * All server addresses are in ENDPOINTS below. There are two sets:
 *  - the real server (Habiba's server/accounts.py and Fatema's /missed route)
 *  - the in-browser mock server (only with ?mock in the address), which has
 *    its own simpler routes under /api/ and is used for testing.
 * The rest of the client doesn't know the difference: this file converts
 * both kinds of replies to the same shapes.
 */

const enc = encodeURIComponent;

// ?mock in the address = use the fake server inside the browser.
const MOCK = typeof location !== "undefined" && new URLSearchParams(location.search).has("mock");

const ENDPOINTS = MOCK
  ? {
      register: () => "/api/register",                  // POST {username, password}
      login: () => "/api/login",                        // POST {username, password}
      users: () => "/api/users",                        // GET  -> [{username, online}]
      groups: (me) => `/api/groups?user=${enc(me)}`,    // GET  -> [{groupId, name, members}]
      createGroup: () => "/api/groups",                 // POST {name, members, creator}
      missed: (me, after) => `/missed/${enc(me)}${after ? `?after=${enc(after)}` : ""}`,
    }
  : {
      register: () => "/register",                      // POST {username, password}
      login: () => "/login",                            // POST {username, password}
      users: () => "/users",                            // GET  -> ["alice", "bob", ...]
      groups: (me) => `/groups/${enc(me)}`,             // GET  -> [{groupId, name}, ...]
      createGroup: () => "/groups",                     // POST {groupId, name, members}
      // GET -> chat messages for `me` saved after msgId `after` (no `after` = full history)
      missed: (me, after) => `/missed/${enc(me)}${after ? `?after=${enc(after)}` : ""}`,
    };

/** Send a JSON request and return the parsed JSON, or throw with the server's error text. */
async function request(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("Can't reach the server. Check the Wi-Fi.");
  }

  let data = null;
  try {
    data = await res.json();
  } catch { /* empty or non-JSON body */ }

  if (!res.ok) {
    const err = new Error(data?.error || errorText(data?.detail) || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

/** FastAPI sends `detail` as a string, or as a list of problems for invalid input. */
function errorText(detail) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join("; ");
  return null;
}

/** A new group id made on the phone (the real server expects the client to choose it). */
function newGroupId() {
  return `g${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

export const api = {
  register: (username, password) => request("POST", ENDPOINTS.register(), { username, password }),
  login: (username, password) => request("POST", ENDPOINTS.login(), { username, password }),

  /** Always returns [{ username, online }]. The real server sends only names, so no online info. */
  async getUsers() {
    const data = await request("GET", ENDPOINTS.users());
    if (!Array.isArray(data)) return [];
    return data.map((u) => (typeof u === "string" ? { username: u, online: false } : u));
  },

  /** Always returns [{ groupId, name, members }]. The real server doesn't send members. */
  async getGroups(me) {
    const data = await request("GET", ENDPOINTS.groups(me));
    if (!Array.isArray(data)) return [];
    return data.map((g) => ({ ...g, members: g.members || [] }));
  },

  /** Create a group (the creator is always a member) and return { groupId, name, members }. */
  async createGroup(me, name, members) {
    const all = [...new Set([me, ...members])];
    if (MOCK) return request("POST", ENDPOINTS.createGroup(), { name, members, creator: me });
    const groupId = newGroupId();
    await request("POST", ENDPOINTS.createGroup(), { groupId, name, members: all });
    return { groupId, name, members: all };
  },

  /** Messages saved after `afterMsgId` (or everything, if null). Always returns an array. */
  async getMissed(me, afterMsgId) {
    const data = await request("GET", ENDPOINTS.missed(me, afterMsgId));
    if (Array.isArray(data)) return data;
    if (Array.isArray(data?.messages)) return data.messages;
    throw new Error(data?.error || "unexpected reply"); // e.g. {"error": "not ready"}
  },
};
