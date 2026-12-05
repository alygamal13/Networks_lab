/**
 * main.js
 * Entry point. Shows the login screen, then connects the modules:
 *
 *   ui.js  --user actions-->  main.js --> sync.js --> protocol.js (Fatema) --> server
 *   ui.js  <--redraws------  state.js <-- sync.js <-- protocol.js <-- server
 *
 * Open the page with ?mock (e.g. http://localhost:8000/?mock) to run with a
 * fake server inside the browser, so the screen can be tested without the
 * real server. protocol.js runs unchanged in both cases.
 */

import { state, setContacts, setGroups, upsertGroup, setOpenChat, resetState, isGroupKey } from "./state.js";
import { initSync, startConnection, switchProtocol, stopConnection, sendChat } from "./sync.js";
import { getSavedSession, saveSession, clearSession, setupLoginForm } from "./auth.js";
import { api } from "./api.js";
import { isValidUsername } from "./utils.js";
import * as ui from "./ui.js";

const MOCK_MODE = new URLSearchParams(location.search).has("mock");

/* The two protocols in protocol.js (F5: the switch in the chat list header). */
const PROTOCOLS = [
  { id: "ws", name: "WebSocket" },        // Protocol 1
  { id: "sse", name: "HTTP + SSE" },      // Protocol 2
];

let currentProtocol = "ws";
let refreshTimer = null;

/* ---------- startup ---------- */

async function boot() {
  if (MOCK_MODE) {
    // Replace the browser's WebSocket / EventSource / fetch with a fake server.
    const mock = await import("./mock-server.js");
    mock.installMockServer();
  }

  if (!window.ChatProtocol) {
    document.body.textContent = "protocol.js did not load. It must be in the client folder next to index.html.";
    return;
  }

  initSync({
    onOpen: refreshContacts,
    onUnknownSender: refreshContacts,
    onError: ui.showToast,
  });

  ui.bindUi({
    openChat,
    closeChat,
    send: handleSend,
    logout: () => handleLogout(),
    createGroup: handleCreateGroup,
    changeProtocol: handleChangeProtocol,
    startChat,
  });
  setupLoginForm({ api, onLoggedIn: startApp });

  const session = getSavedSession();
  if (session) startApp(session);
  else ui.showLogin();
}

/** Runs after login (or on page load if already logged in). */
function startApp(session) {
  saveSession(session);
  state.me = session.username;
  ui.showMain();

  refreshContacts();
  clearInterval(refreshTimer);
  // The protocol has no "user joined / went online" message, so we ask the
  // server for the user list every few seconds. It's a tiny request on a LAN.
  refreshTimer = setInterval(refreshContacts, 5000);

  currentProtocol = savedProtocol();
  ui.fillProtocolSelect(PROTOCOLS, currentProtocol);
  ui.setProtocolName(protocolName(currentProtocol));
  startConnection(currentProtocol);
}

/* ---------- protocol switch ---------- */

function protocolName(id) {
  return PROTOCOLS.find((p) => p.id === id)?.name || id;
}

function savedProtocol() {
  const saved = localStorage.getItem("protocol");
  return PROTOCOLS.some((p) => p.id === saved) ? saved : "ws";
}

function handleChangeProtocol(id) {
  if (id === currentProtocol || !PROTOCOLS.some((p) => p.id === id)) return;
  currentProtocol = id;
  try {
    localStorage.setItem("protocol", id);
  } catch { /* not critical */ }
  ui.setProtocolName(protocolName(id));
  // Chats and seen msgIds stay the same, so nothing is shown twice.
  switchProtocol(id);
}

/* ---------- contacts and groups ---------- */

let refreshing = false;
let refreshAgain = false;

/** Reload users and groups from the server. Several calls at once collapse into one. */
async function refreshContacts() {
  if (!state.me) return;
  if (refreshing) {
    refreshAgain = true;
    return;
  }
  refreshing = true;
  // Users and groups are loaded separately, so one missing on the server
  // doesn't stop the other from showing.
  const [users, groups] = await Promise.allSettled([api.getUsers(), api.getGroups(state.me)]);
  if (users.status === "fulfilled") setContacts(users.value);
  if (groups.status === "fulfilled") setGroups(groups.value);
  refreshing = false;
  if (refreshAgain) {
    refreshAgain = false;
    refreshContacts();
  }
}

async function handleCreateGroup(name, members) {
  try {
    const group = await api.createGroup(state.me, name, members);
    upsertGroup(group);
    ui.closeGroupDialog();
    openChat(`group:${group.groupId}`);
  } catch (err) {
    ui.showGroupError(err.message);
  }
}

/* ---------- chats ---------- */

/**
 * On a phone, opening a chat adds a browser history entry, so the phone's
 * back button returns to the chat list instead of leaving the app.
 */
function openChat(key) {
  if (!state.openChat && window.innerWidth < 760) history.pushState({ chat: key }, "");
  setOpenChat(key);
}

function closeChat() {
  if (history.state?.chat) history.back(); // triggers popstate below
  else setOpenChat(null);
  refreshContacts(); // fresh list and online dots when going back
}

window.addEventListener("popstate", () => {
  if (state.openChat) setOpenChat(null);
});

/** "Start a chat" box. Returns true if the chat was opened. */
function startChat(username) {
  if (!username) return false;
  if (!isValidUsername(username)) {
    ui.showToast("Usernames are 1-20 letters, numbers, _ . or -");
    return false;
  }
  if (username === state.me) {
    ui.showToast("That's you.");
    return false;
  }
  openChat(username);
  return true;
}

/** Send the typed text to the open chat (a person or a group). */
function handleSend(text) {
  const key = state.openChat;
  if (!key) return;

  try {
    if (isGroupKey(key)) {
      const group = state.groups.get(key.slice(6));
      sendChat({ groupId: group ? group.groupId : key.slice(6), body: text });
    } else {
      sendChat({ to: key, body: text });
    }
  } catch (err) {
    ui.showToast(err.message); // e.g. message too long
  }
}

/* ---------- logout ---------- */

function handleLogout(message) {
  stopConnection();
  clearInterval(refreshTimer);
  clearSession();
  resetState();
  ui.showLogin(message);
}

boot();
