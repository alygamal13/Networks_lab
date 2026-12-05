/**
 * ui.js
 * Everything that draws on the screen (Z1, Z2 display part, Z5 group view).
 * It reads from state.js and never talks to the network itself; user
 * actions are passed to handler functions given by main.js.
 *
 * Rendering is batched: when sync delivers 100 messages at once, we redraw
 * once on the next animation frame instead of 100 times.
 */

import { state, chatList, chatTitle, isGroupKey, onStateChange } from "./state.js";
import { pendingCount } from "./sync.js";
import { el, formatTime } from "./utils.js";

const $ = (id) => document.getElementById(id);

let handlers = {};
let protocolName = "";

/* ---------- small helpers ---------- */

/** Same name always gets the same avatar colour. */
function colourFor(name) {
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return `hsl(${hash % 360} 38% 42%)`;
}

function fillAvatar(node, name, { isGroup = false, online } = {}) {
  node.textContent = name ? name[0] : "?";
  node.style.background = colourFor(name || "?");
  node.classList.toggle("group", isGroup);
  node.classList.toggle("online", online === true);
}

/** Build a small icon. Paths are fixed strings in this file, never user data. */
const ICONS = {
  clock: "M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  tick: "M5 13l4 4L19 7",
  alert: "M12 8v5M12 16.5v.5M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
};

/** Icon and hover text for each status of my own messages. */
const STATUS_LOOK = {
  pending: { icon: "clock", title: "Waiting for the server" },
  sent: { icon: "tick", title: "Delivered to server" },
  failed: { icon: "alert", title: "Not sent: the server rejected it" },
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", ICONS[name]);
  svg.appendChild(path);
  return svg;
}

/* ---------- batched rendering ---------- */

const dirty = { list: false, chat: false, conn: false };
let frameRequested = false;
let scrollToEnd = false;

function schedule(parts) {
  // Only ever turn flags ON here. (Copying `false` over would cancel a redraw
  // another message already asked for in this same frame.)
  for (const [part, needed] of Object.entries(parts)) if (needed) dirty[part] = true;
  if (frameRequested) return;
  frameRequested = true;
  requestAnimationFrame(() => {
    frameRequested = false;
    if (dirty.list) renderChatList();
    if (dirty.chat) renderChat();
    if (dirty.conn) renderConnection();
    dirty.list = dirty.chat = dirty.conn = false;
  });
}

/** React to state changes by redrawing only the affected parts. */
onStateChange((kind, key) => {
  if (kind === "messages") {
    schedule({ list: true, conn: true, chat: key === state.openChat });
  } else if (kind === "contacts") {
    schedule({ list: true, chat: true });
  } else if (kind === "open") {
    scrollToEnd = true;
    schedule({ list: true, chat: true });
  } else if (kind === "connection") {
    schedule({ conn: true });
  }
});

/* ---------- screens ---------- */

export function showLogin(message) {
  $("main").hidden = true;
  $("login-screen").hidden = false;
  const box = $("login-error");
  box.textContent = message || "";
  box.hidden = !message;
  $("login-username").focus();
}

export function showMain() {
  $("login-screen").hidden = true;
  $("main").hidden = false;
  $("me-name").textContent = state.me;
  fillAvatar($("me-avatar"), state.me);
  schedule({ list: true, chat: true, conn: true });
}

/* ---------- chat list ---------- */

function previewText(msg) {
  if (!msg) return "";
  if (msg.from === state.me) return `You: ${msg.body}`;
  const inGroup = msg.groupId !== null && msg.groupId !== undefined;
  return inGroup ? `${msg.from}: ${msg.body}` : msg.body;
}

function renderChatList() {
  const list = $("chat-list");
  const rows = chatList();
  list.replaceChildren();

  for (const row of rows) {
    const li = el("li", "chat-row");
    li.dataset.key = row.key;
    if (row.key === state.openChat) li.classList.add("active");

    const avatar = el("span", "avatar");
    fillAvatar(avatar, row.title, { isGroup: row.isGroup, online: row.online });

    const main = el("div", "row-main");
    const top = el("div", "row-top");
    top.append(el("strong", null, row.title), el("span", "row-time", formatTime(row.last?.timestamp)));

    const bottom = el("div", "row-bottom");
    const preview = row.last
      ? previewText(row.last)
      : row.isGroup
        ? "Group created"
        : row.online
          ? "online"
          : "Say hi";
    bottom.append(el("span", "row-preview", preview));
    if (row.unread > 0) bottom.append(el("span", "badge", String(row.unread)));

    main.append(top, bottom);
    li.append(avatar, main);
    list.append(li);
  }

  $("empty-list").hidden = rows.length > 0;
}

/* ---------- open chat ---------- */

function renderChatHeader(key) {
  const title = chatTitle(key);
  const isGroup = isGroupKey(key);
  $("chat-title").textContent = title;

  let subtitle = "";
  let online;
  if (isGroup) {
    const g = state.groups.get(key.slice(6));
    if (g) subtitle = g.members.map((m) => (m === state.me ? "you" : m)).join(", ");
  } else {
    online = state.contacts.get(key)?.online;
    subtitle = online === true ? "online" : online === false ? "offline" : "";
  }
  $("chat-subtitle").textContent = subtitle;
  fillAvatar($("chat-avatar"), title, { isGroup, online });
}

function renderMessage(msg, prev, isGroup) {
  const mine = msg.from === state.me;
  const li = el("li", `msg ${mine ? "mine" : "theirs"}`);
  li.dataset.msgId = msg.msgId;
  if (!prev || prev.from !== msg.from) li.classList.add("first");

  // In groups, show who sent it (only on the first of a run of messages).
  if (isGroup && !mine && (!prev || prev.from !== msg.from)) {
    const sender = el("span", "sender", msg.from);
    sender.style.color = colourFor(msg.from);
    li.append(sender);
  }

  li.append(el("p", "body", msg.body));

  const meta = el("span", "meta", formatTime(msg.timestamp));
  if (mine) {
    // clock = waiting for the server, tick = server stored it (ACK received)
    const look = STATUS_LOOK[msg.status] || STATUS_LOOK.sent;
    const status = el("span", msg.status in STATUS_LOOK ? msg.status : "sent");
    status.title = look.title;
    status.append(icon(look.icon));
    meta.append(status);
  }
  li.append(meta);
  return li;
}

function renderChat() {
  const key = state.openChat;
  $("main").classList.toggle("chat-open", Boolean(key));
  $("chat-view").hidden = !key;
  $("no-chat").hidden = Boolean(key);
  if (!key) return;

  renderChatHeader(key);

  const box = $("messages");
  // Keep the user's scroll position unless they were already at the bottom.
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;

  const log = state.chats.get(key) || [];
  const isGroup = isGroupKey(key);
  box.replaceChildren(...log.map((m, i) => renderMessage(m, log[i - 1], isGroup)));

  const lastIsMine = log.length && log[log.length - 1].from === state.me;
  if (scrollToEnd || nearBottom || lastIsMine) box.scrollTop = box.scrollHeight;
  scrollToEnd = false;
}

/* ---------- connection status ---------- */

export function setProtocolName(name) {
  protocolName = name;
  schedule({ conn: true });
}

function renderConnection() {
  const status = $("conn-status");
  const labels = { online: "Online", connecting: "Connecting…", offline: "Offline" };
  // e.g. "Online · WebSocket · 12 ms" (ms = send-to-ACK time of my last message)
  const rtt = state.connection === "online" && state.lastRtt !== null ? ` · ${state.lastRtt} ms` : "";
  status.textContent = `${labels[state.connection]}${protocolName ? ` · ${protocolName}` : ""}${rtt}`;
  status.className = `conn-status ${state.connection}`;

  const waiting = pendingCount();
  const banner = $("conn-banner");
  if (state.connection !== "online") {
    banner.textContent =
      waiting > 0
        ? `Not connected. ${waiting} message${waiting > 1 ? "s" : ""} will send when you're back.`
        : "Not connected. Reconnecting…";
    banner.hidden = false;
  } else {
    banner.hidden = true;
  }
}

/* ---------- protocol picker ---------- */

export function fillProtocolSelect(options, selectedId) {
  const select = $("protocol-select");
  select.replaceChildren(
    ...options.map((o) => {
      const opt = el("option", null, o.name);
      opt.value = o.id;
      opt.selected = o.id === selectedId;
      return opt;
    })
  );
  select.disabled = options.length < 2;
}

/* ---------- new group dialog ---------- */

function openGroupDialog() {
  const box = $("group-members");
  const users = [...state.contacts.keys()].sort();
  box.replaceChildren(
    ...users.map((name) => {
      const label = el("label");
      const check = el("input");
      check.type = "checkbox";
      check.value = name;
      label.append(check, document.createTextNode(name));
      return label;
    })
  );
  if (!users.length) box.append(el("p", "empty", "No other users yet."));
  $("group-name").value = "";
  $("group-error").hidden = true;
  $("group-dialog").hidden = false;
  $("group-name").focus();
}

export function closeGroupDialog() {
  $("group-dialog").hidden = true;
}

export function showGroupError(text) {
  $("group-error").textContent = text;
  $("group-error").hidden = false;
}

/* ---------- toast ---------- */

let toastTimer = null;
export function showToast(text) {
  const t = $("toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 3500);
}

/* ---------- user input ---------- */

/**
 * Connect buttons and forms to the handlers from main.js:
 * { openChat(key), closeChat(), send(text), logout(), createGroup(name, members),
 *   changeProtocol(id), startChat(username) }
 */
export function bindUi(h) {
  handlers = h;

  // One click listener for the whole list (event delegation).
  $("chat-list").addEventListener("click", (e) => {
    const row = e.target.closest(".chat-row");
    if (row) handlers.openChat(row.dataset.key);
  });

  $("back-btn").addEventListener("click", () => handlers.closeChat());

  // "Start a chat" box: type a username and press Enter.
  $("start-chat").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("start-chat-input");
    if (handlers.startChat(input.value.trim())) input.value = "";
  });

  const composerForm = $("composer");
  const msgBox = $("message-input");

  // The box grows with the text, up to the max-height set in style.css.
  const autoGrow = () => {
    msgBox.style.height = "auto";
    msgBox.style.height = msgBox.scrollHeight + "px";
  };
  msgBox.addEventListener("input", autoGrow);

  // Computer: Enter sends, Shift+Enter makes a new line.
  // Phone (touch screen): Enter makes a new line, the Send button sends.
  const isTouch = window.matchMedia("(pointer: coarse)").matches;
  msgBox.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !isTouch && !e.isComposing) {
      e.preventDefault();
      composerForm.requestSubmit();
    }
  });

  composerForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = msgBox.value;       // sent exactly as typed, no trim
    if (!text.trim()) return;        // only blank messages are rejected
    handlers.send(text);
    msgBox.value = "";
    autoGrow();
    msgBox.focus();
  });

  // When the phone keyboard opens, the message area gets shorter. If the
  // user was at the bottom, keep the newest message visible.
  const box = $("messages");
  let atBottom = true;
  box.addEventListener("scroll", () => {
    atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  });
  new ResizeObserver(() => {
    if (atBottom) box.scrollTop = box.scrollHeight;
  }).observe(box);

  $("logout-btn").addEventListener("click", () => handlers.logout());
  $("protocol-select").addEventListener("change", (e) => handlers.changeProtocol(e.target.value));

  $("new-group-btn").addEventListener("click", openGroupDialog);
  $("group-cancel").addEventListener("click", closeGroupDialog);
  $("group-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const name = $("group-name").value.trim();
    const members = [...$("group-members").querySelectorAll("input:checked")].map((c) => c.value);
    if (!name) return showGroupError("Give the group a name.");
    if (members.length < 1) return showGroupError("Pick at least one member.");
    handlers.createGroup(name, members);
  });
}
