/**
 * mock-server.js  (TESTING ONLY: loaded when the page is opened with ?mock)
 *
 * A pretend server that runs inside the browser, so the screen can be
 * tested before the real server is finished. It swaps the browser's
 * WebSocket, EventSource and fetch for fakes, which means Fatema's real
 * protocol.js runs unchanged on top of it (both protocols).
 *
 *   "database" = localStorage (shared by all tabs of this site)
 *   "network"  = BroadcastChannel (tabs tell each other about new messages)
 *
 * Use: open two tabs at http://localhost:8000/?mock and register two users.
 * The "Mock server" pill (bottom left) can simulate:
 *   - Offline: connections drop and every request fails
 *   - Flaky network: some messages are lost, some receipts are lost,
 *     some messages arrive twice
 *
 * The fake server follows the team rule: check -> save -> deliver -> receipt,
 * and a duplicate msgId gets a receipt again but is not saved or delivered again.
 */

import { loadJSON, saveJSON, el } from "./utils.js";

const DB_KEY = "mock-db";
const CHANNEL = "mock-chat";
const flags = { offline: false, flaky: false };
const sockets = new Set(); // open fake WebSockets in this tab
const streams = new Set(); // open fake SSE streams in this tab
const realFetch = window.fetch.bind(window);
let outChannel = null;     // used to tell other tabs about new messages

/* ---------- fake database ---------- */

function loadDb() {
  return loadJSON(localStorage, DB_KEY, {
    users: {},       // username -> { password }  (plain text: mock only!)
    online: {},      // username -> true/false
    messages: [],    // saved messages, in the order they were saved
    groups: [],      // { groupId, name, members }
    nextGroupId: 1,
    nextSeq: 1,      // like SQLite's rowid: 1, 2, 3...
  });
}

function saveDb(db) {
  saveJSON(localStorage, DB_KEY, db);
}

function userExists(name) {
  return Boolean(loadDb().users[name]);
}

function setOnline(name, online) {
  if (!name) return;
  const db = loadDb();
  db.online[name] = online;
  saveDb(db);
}

/** Does this message belong to this user? (sender, receiver, or group member) */
function involves(msg, user, db) {
  if (msg.groupId !== null && msg.groupId !== undefined) {
    const g = db.groups.find((x) => String(x.groupId) === String(msg.groupId));
    return Boolean(g && g.members.includes(user));
  }
  return msg.from === user || msg.to === user;
}

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const latency = () => 30 + Math.random() * 90; // random, so messages can arrive out of order
const chance = (p) => flags.flaky && Math.random() < p;

/* ---------- fake server logic (same for both protocols) ---------- */

/** A chat message arrives at the server. Returns the reply (ack or error). */
function serverReceive(raw, user) {
  let msg;
  try {
    msg = JSON.parse(raw);
  } catch {
    return { type: "error", reason: "Not JSON" };
  }
  const oneTarget = (msg.to === null) !== (msg.groupId === null);
  if (msg.type !== "chat" || typeof msg.msgId !== "string" || !msg.body || !oneTarget || msg.from !== user) {
    return { type: "error", msgId: msg.msgId, reason: "Bad message format" };
  }

  // 1. check   2. save   3. deliver   4. receipt
  const db = loadDb();
  let saved = db.messages.find((m) => m.msgId === msg.msgId);
  if (!saved) {
    saved = { ...msg, seq: db.nextSeq++ }; // the server adds seq when saving (team proposal)
    db.messages.push(saved);
    saveDb(db);
    outChannel.postMessage({ kind: "chat", msg: saved }); // delivered by each tab's open connections
  }
  // Duplicate msgId: not saved or delivered again, but still gets a receipt.
  return { type: "ack", from: "server", msgId: saved.msgId, seq: saved.seq, body: null };
}

/** Push something from the server to one open connection, after network delay. */
function pushTo(conn, obj) {
  const raw = JSON.stringify(obj);
  setTimeout(() => conn.isOpen && conn.emit(raw), latency());
  if (obj.type === "chat" && chance(0.3)) {
    setTimeout(() => conn.isOpen && conn.emit(raw), latency() + 60); // arrives twice
  }
}

/** Another tab saved a message: deliver it to the matching connections in this tab. */
function onBroadcast(event) {
  if (event.kind !== "chat") return;
  const db = loadDb();
  for (const conn of [...sockets, ...streams]) {
    if (event.msg.from !== conn.user && involves(event.msg, conn.user, db)) pushTo(conn, event.msg);
  }
}

/* ---------- fake WebSocket (Protocol 1) ---------- */

class FakeWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.onopen = this.onmessage = this.onclose = this.onerror = null;
    const m = /\/ws\/([^/?]+)/.exec(url);
    this.user = m ? decodeURIComponent(m[1]) : null;

    setTimeout(() => {
      if (this.readyState !== 0) return; // closed before it opened
      if (flags.offline || !userExists(this.user)) {
        this.readyState = 3;
        this.onerror?.({});
        this.onclose?.({ code: 1006 });
        return;
      }
      this.readyState = 1;
      sockets.add(this);
      setOnline(this.user, true);
      this.onopen?.({});
    }, 80);
  }

  get isOpen() {
    return this.readyState === 1;
  }

  emit(raw) {
    this.onmessage?.({ data: raw });
  }

  send(data) {
    if (this.readyState !== 1) throw new Error("WebSocket is not open");
    const raw = String(data);
    setTimeout(() => {
      if (!this.isOpen) return;          // connection dropped: never arrived
      if (chance(0.2)) return;           // lost on the way to the server
      const reply = serverReceive(raw, this.user);
      if (chance(0.3)) return;           // receipt lost on the way back
      pushTo(this, reply);
    }, latency());
  }

  close() {
    if (this.readyState >= 2) return;
    this.readyState = 3;
    sockets.delete(this);
    setOnline(this.user, false);
    setTimeout(() => this.onclose?.({ code: 1000 }), 0);
  }

  /** Simulated network drop. */
  drop() {
    if (!this.isOpen) return;
    this.readyState = 3;
    sockets.delete(this);
    setOnline(this.user, false);
    this.onerror?.({});
    this.onclose?.({ code: 1006 });
  }
}

/* ---------- fake EventSource (Protocol 2, receiving side) ---------- */

class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;

  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.onopen = this.onmessage = this.onerror = null;
    const m = /\/events\/([^/?]+)/.exec(url);
    this.user = m ? decodeURIComponent(m[1]) : null;
    this.tryOpen(80);
  }

  get isOpen() {
    return this.readyState === 1;
  }

  emit(raw) {
    this.onmessage?.({ data: raw });
  }

  /** Like a real EventSource: if it fails, stay CONNECTING and retry by itself. */
  tryOpen(delay) {
    this.timer = setTimeout(() => {
      if (this.readyState === 2) return;
      if (!userExists(this.user)) {
        this.readyState = 2; // server refused: no more retries
        this.onerror?.({});
        return;
      }
      if (flags.offline) {
        this.onerror?.({});
        this.tryOpen(1500);
        return;
      }
      this.readyState = 1;
      streams.add(this);
      setOnline(this.user, true);
      this.onopen?.({});
    }, delay);
  }

  close() {
    clearTimeout(this.timer);
    if (this.readyState === 1) setOnline(this.user, false);
    this.readyState = 2;
    streams.delete(this);
  }

  /** Simulated network drop: the browser would retry by itself. */
  drop() {
    if (!this.isOpen) return;
    this.readyState = 0;
    streams.delete(this);
    setOnline(this.user, false);
    this.onerror?.({});
    this.tryOpen(1500);
  }
}

/* ---------- fake HTTP (Protocol 2 sending side + REST) ---------- */

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json" } });
}

async function fakeFetch(input, init = {}) {
  const url = new URL(typeof input === "string" ? input : input.url, location.href);
  const path = url.pathname;
  const isMock = /^\/(api|send|missed)\//.test(path);
  if (!isMock) return realFetch(input, init);

  await wait(latency());
  if (flags.offline) throw new TypeError("Failed to fetch");

  const method = (init.method || "GET").toUpperCase();
  const body = init.body ? JSON.parse(init.body) : null;
  const db = loadDb();
  let m;

  // Protocol 2: one POST per message, the response is the receipt.
  if ((m = /^\/send\/([^/]+)$/.exec(path)) && method === "POST") {
    if (chance(0.2)) throw new TypeError("Failed to fetch"); // lost on the way
    const reply = serverReceive(init.body, decodeURIComponent(m[1]));
    if (chance(0.3)) throw new TypeError("Failed to fetch"); // receipt lost
    return json(reply, reply.type === "error" ? 400 : 200);
  }

  // Missed messages: everything for this user saved after msgId `after`.
  if ((m = /^\/missed\/([^/]+)$/.exec(path)) && method === "GET") {
    const user = decodeURIComponent(m[1]);
    const mine = db.messages.filter((x) => involves(x, user, db));
    const after = url.searchParams.get("after");
    const idx = after ? mine.findIndex((x) => x.msgId === after) : -1;
    return json(idx >= 0 ? mine.slice(idx + 1) : mine);
  }

  if (path === "/api/register" && method === "POST") {
    if (db.users[body.username]) return json({ error: "That username is taken." }, 409);
    db.users[body.username] = { password: body.password };
    saveDb(db);
    return json({ username: body.username });
  }

  if (path === "/api/login" && method === "POST") {
    const u = db.users[body.username];
    if (!u || u.password !== body.password) return json({ error: "Wrong username or password." }, 401);
    return json({ username: body.username });
  }

  if (path === "/api/users" && method === "GET") {
    return json(Object.keys(db.users).map((username) => ({ username, online: Boolean(db.online[username]) })));
  }

  if (path === "/api/groups" && method === "GET") {
    const user = url.searchParams.get("user");
    return json(db.groups.filter((g) => g.members.includes(user)));
  }

  if (path === "/api/groups" && method === "POST") {
    const group = {
      groupId: db.nextGroupId++,
      name: body.name,
      members: [...new Set([body.creator, ...body.members])],
    };
    db.groups.push(group);
    saveDb(db);
    return json(group);
  }

  return json({ error: "Not found (mock)" }, 404);
}

/* ---------- install + testing panel ---------- */

export function installMockServer() {
  window.WebSocket = FakeWebSocket;
  window.EventSource = FakeEventSource;
  window.fetch = fakeFetch;

  outChannel = new BroadcastChannel(CHANNEL);
  const inChannel = new BroadcastChannel(CHANNEL); // a second object, so this tab hears its own posts too
  inChannel.onmessage = (e) => onBroadcast(e.data);

  window.addEventListener("pagehide", () => {
    for (const c of [...sockets, ...streams]) setOnline(c.user, false);
  });

  installPanel();
}

function installPanel() {
  // <details> = a small collapsed pill, so it doesn't cover the app on a phone
  const panel = el("details", "mock-panel");
  panel.append(el("summary", null, "Mock server"));

  function toggle(id, text, onChange) {
    const label = el("label");
    const box = el("input");
    box.type = "checkbox";
    box.id = id;
    box.addEventListener("change", () => onChange(box.checked));
    label.append(box, document.createTextNode(text));
    panel.append(label);
  }

  toggle("mock-offline", "Offline", (on) => {
    flags.offline = on;
    if (on) {
      for (const c of [...sockets, ...streams]) c.drop(); // connections die
      window.dispatchEvent(new Event("offline"));      // like Wi-Fi turning off
    } else {
      window.dispatchEvent(new Event("online"));       // like Wi-Fi coming back
    }
  });
  toggle("mock-flaky", "Flaky network", (on) => (flags.flaky = on));

  const reset = el("button", "btn ghost", "Reset mock data");
  reset.type = "button";
  reset.style.padding = "4px";
  reset.addEventListener("click", () => {
    localStorage.clear();
    sessionStorage.clear();
    location.reload();
  });
  panel.append(reset);

  document.body.append(panel);
}
