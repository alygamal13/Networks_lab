/**
 * api.js
 * Plain HTTP requests for everything that is NOT sending/receiving a chat
 * message: register, login, user list, groups, and "missed messages".
 * (Sending and receiving go through protocol.js, Fatema's part.)
 *
 * All server addresses are in ENDPOINTS below, so if the server uses
 * different paths, only this block changes.
 */

const enc = encodeURIComponent;

// TODO(team): confirm these paths with Habiba (H2, H3) and Aly (A5).
const ENDPOINTS = {
  register: () => "/api/register",                       // POST {username, password}
  login: () => "/api/login",                             // POST {username, password}
  users: () => "/api/users",                             // GET  -> [{username, online}]
  groups: (me) => `/api/groups?user=${enc(me)}`,         // GET  -> [{groupId, name, members}]
  createGroup: () => "/api/groups",                      // POST {name, members, creator}
  // GET -> list of chat messages for `me` saved after msgId `after`
  // (no `after` = full history). Calls Habiba's get_missed().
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
    const err = new Error(data?.error || data?.detail || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export const api = {
  register: (username, password) => request("POST", ENDPOINTS.register(), { username, password }),
  login: (username, password) => request("POST", ENDPOINTS.login(), { username, password }),
  getUsers: () => request("GET", ENDPOINTS.users()),
  getGroups: (me) => request("GET", ENDPOINTS.groups(me)),
  createGroup: (me, name, members) => request("POST", ENDPOINTS.createGroup(), { name, members, creator: me }),

  /** Messages saved after `afterMsgId` (or everything, if null). Always returns an array. */
  async getMissed(me, afterMsgId) {
    const data = await request("GET", ENDPOINTS.missed(me, afterMsgId));
    if (Array.isArray(data)) return data;
    if (Array.isArray(data?.messages)) return data.messages;
    throw new Error(data?.error || "unexpected reply"); // e.g. {"error": "not ready"}
  },
};
