/**
 * state.js
 * Everything the client knows, kept in memory, plus the rules for adding
 * messages to it. Other modules change state only through these functions,
 * and the UI re-renders when it hears a change event.
 *
 * Key ideas (Z4 duplicate filtering + ordering):
 *  - Every message has a msgId created by the sender's phone.
 *  - `seen` holds every msgId already on screen. A second copy is dropped.
 *  - Messages are sorted by the sender's timestamp, which travels inside
 *    the message, so every phone (and every reload) shows the same order.
 */
import { loadJSON, saveJSON } from "./utils.js";

export const state = {
  me: null,              // logged-in username
  token: null,           // login token from the server
  contacts: new Map(),   // username -> { username, online }
  groups: new Map(),     // groupId (string) -> { groupId, name, members }
  chats: new Map(),      // chatKey -> array of messages, sorted by seq
  byId: new Map(),       // msgId -> message object (fast lookup for ACKs)
  seen: new Set(),       // msgIds already shown (duplicate filter)
  lastMsgId: null,       // msgId of the newest message received from the server (for "missed messages")
  lastRtt: null,         // time from send to ack of my last message, in ms (shown in the header)
  unread: new Map(),     // chatKey -> number of unread messages
  openChat: null,        // chatKey shown on screen, or null
  connection: "offline", // "offline" | "connecting" | "online"
};

/* ---------- change notifications ---------- */

const listeners = [];

/** Register a function called as fn(kind, key) whenever state changes. */
export function onStateChange(fn) {
  listeners.push(fn);
}

function emit(kind, key) {
  for (const fn of listeners) fn(kind, key);
}

/* ---------- chat keys ---------- */

/**
 * Which chat log a message belongs to.
 *  - group message      -> "group:<groupId>"
 *  - I sent it          -> the receiver's username
 *  - someone sent it    -> the sender's username
 */
export function chatKeyOf(msg) {
  if (msg.groupId !== null && msg.groupId !== undefined) return `group:${msg.groupId}`;
  return msg.from === state.me ? msg.to : msg.from;
}

export function isGroupKey(key) {
  return key.startsWith("group:");
}

/* ---------- messages ---------- */

/**
 * Sort by the time the sender wrote the message. The timestamp is part of
 * the message, so all phones sort the same way. If two messages have the
 * exact same time, the server's seq (if any) or else the msgId decides,
 * so even ties come out in the same order everywhere.
 */
function compareMessages(a, b) {
  const byTime = (a.timestamp ?? 0) - (b.timestamp ?? 0);
  if (byTime !== 0) return byTime;
  if (Number.isFinite(a.seq) && Number.isFinite(b.seq)) return a.seq - b.seq;
  return a.msgId < b.msgId ? -1 : a.msgId > b.msgId ? 1 : 0;
}

function insertIntoChat(msg) {
  const key = chatKeyOf(msg);
  if (!state.chats.has(key)) state.chats.set(key, []);
  const log = state.chats.get(key);
  log.push(msg);
  log.sort(compareMessages);
  state.byId.set(msg.msgId, msg);
  return key;
}

/**
 * Handle a chat message from the server (live, sync, or history).
 * Returns true if it was new and added, false if it was a duplicate.
 */
export function receiveMessage(msg, countUnread = true) {
  if (state.seen.has(msg.msgId)) {
    // Duplicate. Special case: if it's my own message still waiting for an
    // ACK, this copy from the server proves it was stored, so mark it sent.
    const local = state.byId.get(msg.msgId);
    if (local && local.status === "pending") markSent(msg.msgId, msg.seq);
    return false;
  }

  state.seen.add(msg.msgId);
  const copy = { ...msg, status: msg.from === state.me ? "sent" : "received" };
  const key = insertIntoChat(copy);

  // If I wrote this message, I had read everything in that chat before it.
  if (msg.from === state.me) readUpTo(key, msg.timestamp ?? 0);

  // Count as unread if it's from someone else, that chat isn't open, and it's newer
  // than the last message I read in that chat (remembered across logins).
  if (countUnread && msg.from !== state.me && state.openChat !== key && (msg.timestamp ?? 0) > lastReadOf(key)) {
    state.unread.set(key, (state.unread.get(key) || 0) + 1);
  }
  // A message arriving in the chat I'm looking at is read straight away.
  if (msg.from !== state.me && state.openChat === key) markRead(key);
  emit("messages", key);
  return true;
}

/** Show a message I just typed, with status "pending" (clock icon). */
export function addOutgoing(msg) {
  state.seen.add(msg.msgId);
  const key = insertIntoChat({ ...msg, status: "pending" });
  emit("messages", key);
}

/** The server confirmed it stored my message (ACK): show a tick. */
export function markSent(msgId, seq) {
  const msg = state.byId.get(msgId);
  if (!msg || msg.status === "sent") return;
  msg.status = "sent";
  if (Number.isFinite(seq)) msg.seq = seq;
  const key = chatKeyOf(msg);
  state.chats.get(key)?.sort(compareMessages);
  emit("messages", key);
}

/** The server rejected my message (error reply): show a red "!" instead of the clock. */
export function markFailed(msgId) {
  const msg = state.byId.get(msgId);
  if (!msg || msg.status === "sent") return;
  msg.status = "failed";
  emit("messages", chatKeyOf(msg));
}

/* ---------- contacts and groups ---------- */

/** Replace the contact list with the server's list of users. */
export function setContacts(users) {
  const next = new Map();
  for (const u of users) {
    if (u.username === state.me) continue;
    next.set(u.username, { username: u.username, online: u.online });
  }
  state.contacts = next;
  emit("contacts");
}

/** Update one user's online dot (from a "presence" message). */
export function setPresence(username, online) {
  if (username === state.me) return;
  const c = state.contacts.get(username) || { username };
  c.online = online;
  state.contacts.set(username, c);
  emit("contacts");
}

export function setGroups(groups) {
  state.groups = new Map(groups.map((g) => [String(g.groupId), g]));
  emit("contacts");
}

export function upsertGroup(group) {
  state.groups.set(String(group.groupId), group);
  emit("contacts");
}

/** True if a message mentions a user or group we don't know yet. */
export function isUnknownSender(msg) {
  if (msg.groupId !== null && msg.groupId !== undefined) {
    return !state.groups.has(String(msg.groupId));
  }
  const other = msg.from === state.me ? msg.to : msg.from;
  return !state.contacts.has(other);
}

/* ---------- remembering what I have read ---------- */

// Per user, in this browser: chatKey -> timestamp of the newest message I have read.
// "__since" is set the first time this user logs in on this browser: everything
// older than that counts as already read, so a first login doesn't show a
// huge unread badge for the whole history.
const readKey = () => `lastRead:${state.me}`;

function readMap() {
  let all = loadJSON(localStorage, readKey(), null);
  if (!all) {
    all = { __since: Date.now() };
    saveJSON(localStorage, readKey(), all);
  }
  return all;
}

function lastReadOf(key) {
  if (!state.me) return 0;
  const all = readMap();
  return all[key] ?? all.__since ?? 0;
}

/**
 * Replying to a chat means I have read it up to that moment: remember that
 * time, and count as unread only the messages from others that are newer.
 */
function readUpTo(key, ts) {
  if (!state.me) return;
  const all = readMap();
  if ((all[key] ?? 0) < ts) {
    all[key] = ts;
    saveJSON(localStorage, readKey(), all);
  }
  const log = state.chats.get(key) || [];
  const newer = log.filter((m) => m.from !== state.me && (m.timestamp ?? 0) > ts).length;
  state.unread.set(key, newer);
}

/** Remember that I have read everything currently in this chat. */
function markRead(key) {
  const log = state.chats.get(key);
  if (!state.me || !log || log.length === 0) return;
  const newest = log[log.length - 1].timestamp ?? 0;
  const all = readMap();
  if ((all[key] ?? 0) >= newest) return;
  all[key] = newest;
  saveJSON(localStorage, readKey(), all);
}

/* ---------- screen state ---------- */

export function setOpenChat(key) {
  state.openChat = key;
  if (key) {
    state.unread.set(key, 0);
    markRead(key);
  }
  emit("open", key);
}

export function setConnection(status) {
  state.connection = status;
  // First connection of this user on this browser: start remembering what has been read.
  if (status === "online" && state.me) readMap();
  emit("connection");
}

/** Display name for a chat key. */
export function chatTitle(key) {
  if (isGroupKey(key)) {
    const g = state.groups.get(key.slice(6));
    return g ? g.name : "Group";
  }
  return key;
}

/**
 * Rows for the contact list: every contact, every group, and any chat that
 * has messages. Most recent conversation first, like WhatsApp.
 */
export function chatList() {
  const keys = new Set([
    ...state.contacts.keys(),
    ...[...state.groups.keys()].map((id) => `group:${id}`),
    ...state.chats.keys(),
  ]);
  const rows = [...keys].map((key) => {
    const log = state.chats.get(key) || [];
    const last = log[log.length - 1] || null;
    return {
      key,
      title: chatTitle(key),
      isGroup: isGroupKey(key),
      online: isGroupKey(key) ? undefined : state.contacts.get(key)?.online,
      last,
      unread: state.unread.get(key) || 0,
    };
  });
  rows.sort((a, b) => {
    const ta = a.last?.timestamp || 0;
    const tb = b.last?.timestamp || 0;
    if (ta !== tb) return tb - ta;
    return a.title.localeCompare(b.title);
  });
  return rows;
}

/** Clear everything (used on logout). */
export function resetState() {
  Object.assign(state, {
    me: null,
    token: null,
    contacts: new Map(),
    groups: new Map(),
    chats: new Map(),
    byId: new Map(),
    seen: new Set(),
    lastMsgId: null,
    lastRtt: null,
    unread: new Map(),
    openChat: null,
    connection: "offline",
  });
}
