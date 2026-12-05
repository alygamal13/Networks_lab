/**
 * sync.js  (Z3 auto-reconnect + offline sync, Z4 duplicate filtering)
 *
 * The screen never talks to the server directly. It uses Fatema's
 * protocol.js (window.ChatProtocol), which:
 *   - opens the connection (WebSocket or HTTP+SSE),
 *   - sends messages and resends them until the server ACKs them,
 *   - tells us about incoming messages, ACKs, errors and status changes.
 *
 * protocol.js leaves two jobs to this file (see its header comment):
 *   1. Reconnect automatically when the connection drops.
 *   2. After every (re)connect, ask the server for the messages we missed.
 * Every incoming message then goes through state.receiveMessage(), which
 * drops duplicates by msgId.
 */

import {
  state,
  receiveMessage,
  addOutgoing,
  markSent,
  markFailed,
  setConnection,
  isUnknownSender,
} from "./state.js";
import { api } from "./api.js";

const RETRY_START_MS = 500; // first reconnect delay
const RETRY_MAX_MS = 4000;  // never wait more than 4 s (the demo needs "instant")

const P = () => window.ChatProtocol; // protocol.js

let running = false;          // true while logged in
let protocol = "ws";          // "ws" (Protocol 1) or "sse" (Protocol 2)
let retryDelay = RETRY_START_MS;
let retryTimer = null;
let hooks = {};               // { onOpen, onUnknownSender, onError } from main.js
let fetchingMissed = false;
let fetchAgain = false;
let caughtUp = false;         // true once "missed messages" succeeded since the last (re)connect

/* ---------- setup (once per page load) ---------- */

/**
 * Register our handlers with protocol.js. protocol.js has no way to remove
 * handlers, so this runs once; the handlers check `running` instead.
 */
export function initSync(newHooks) {
  hooks = newHooks;
  P().on("status", handleStatus);
  P().on("message", handleChat);
  P().on("ack", handleAck);
  P().on("error", handleError);
  addBrowserListeners();
}

/* ---------- public API ---------- */

/** Start connecting after login. */
export function startConnection(protocolName) {
  protocol = protocolName;
  running = true;
  retryDelay = RETRY_START_MS;
  connectNow();
}

/** Protocol switch: protocol.js closes the old connection and resends pending messages on the new one. */
export function switchProtocol(protocolName) {
  protocol = protocolName;
  retryDelay = RETRY_START_MS;
  connectNow();
}

/** Stop everything (logout). `running = false` first, so the "closed" status doesn't trigger a reconnect. */
export function stopConnection() {
  running = false;
  clearTimeout(retryTimer);
  P().disconnect();
  setConnection("offline");
}

/**
 * Send a chat message. protocol.js builds the message, gives it a msgId,
 * and keeps resending it until the server ACKs it (also after a reconnect).
 * We show it straight away with a clock icon.
 */
export function sendChat({ to = null, groupId = null, body }) {
  const timestamp = Date.now();
  const msgId = P().send({ to, groupId, body }); // throws if the message is invalid
  addOutgoing({ msgId, type: "chat", from: state.me, to, groupId, timestamp, body });
}

/** Messages sent but not ACKed yet (for the "will send when you're back" banner). */
export function pendingCount() {
  return P()?.pendingCount() ?? 0;
}

/* ---------- reconnecting (Z3) ---------- */

function connectNow() {
  if (!running) return;
  clearTimeout(retryTimer);
  try {
    P().connect({ userId: state.me, protocol });
  } catch (err) {
    console.error("connect failed:", err);
    scheduleReconnect();
  }
}

/** Try again later; each failure doubles the wait (0.5, 1, 2, 4, 4... seconds). */
function scheduleReconnect() {
  if (!running) return;
  clearTimeout(retryTimer);
  retryTimer = setTimeout(() => {
    if (state.connection !== "online") connectNow();
  }, retryDelay);
  retryDelay = Math.min(retryDelay * 2, RETRY_MAX_MS);
}

/** Reconnect now (Wi-Fi back, screen on), unless we're already connected. */
function reconnectNow() {
  if (!running || state.connection === "online") return;
  retryDelay = RETRY_START_MS;
  connectNow();
}

/** protocol.js reports "connecting" | "open" | "closed". */
function handleStatus(status) {
  if (!running) return;

  if (status === "open") {
    clearTimeout(retryTimer);
    retryDelay = RETRY_START_MS;
    setConnection("online");
    fetchMissed();      // catch up on everything sent while we were away
    hooks.onOpen?.();   // e.g. refresh the contact list
  } else if (status === "connecting") {
    setConnection("connecting");
  } else if (status === "closed") {
    // Protocol 1 never reconnects by itself, so we always schedule it.
    // Protocol 2's browser usually retries by itself, but it gives up for
    // good if the server answers with an error (e.g. 503), so the timer is
    // the safety net there too. If the browser reconnects first, "open"
    // cancels the timer.
    caughtUp = false;
    setConnection("offline");
    scheduleReconnect();
  }
}

/* ---------- missed messages (Z3) ---------- */

/**
 * Ask the server for every message saved after the last one we received.
 * On first load lastMsgId is null, so this loads the full history.
 * If it's called again while a request is running, it runs once more after.
 */
async function fetchMissed() {
  if (!running) return;
  if (fetchingMissed) {
    fetchAgain = true;
    return;
  }
  fetchingMissed = true;
  try {
    // First load (no lastMsgId yet) = the full history: show it, but don't count it as unread.
    const fullHistory = state.lastMsgId === null;
    const messages = await api.getMissed(state.me, state.lastMsgId);
    for (const msg of messages) handleChat(msg, true, !fullHistory);
    caughtUp = true;
  } catch (err) {
    console.warn("missed messages not available:", err.message);
  } finally {
    fetchingMissed = false;
  }
  if (fetchAgain) {
    fetchAgain = false;
    fetchMissed();
  }
}

/* ---------- incoming (Z4) ---------- */

/** Check that a chat message has the fields we need before showing it. */
function isValidChat(m) {
  return (
    m &&
    typeof m.msgId === "string" &&
    typeof m.from === "string" &&
    typeof m.body === "string" &&
    (typeof m.to === "string" || (m.groupId !== null && m.groupId !== undefined))
  );
}

/**
 * Every chat message, live or from "missed messages", comes through here.
 * fromHistory = true when it came from the "missed messages" request.
 */
function handleChat(msg, fromHistory = false, countUnread = true) {
  if (!running) return;
  if (!isValidChat(msg)) {
    console.warn("ignored malformed message:", msg);
    return;
  }
  if (isUnknownSender(msg)) hooks.onUnknownSender?.();

  // Remember the newest message from the server, for the next "missed" request.
  // Live messages only count once we've caught up: if the "missed" request
  // failed, moving lastMsgId forward would skip the gap forever.
  if (fromHistory || caughtUp) state.lastMsgId = msg.msgId;

  receiveMessage(msg, countUnread); // drops it if this msgId is already on screen
}

/** protocol.js: on("ack", (msgId, rttMs)) = the server stored my message. */
function handleAck(msgId, rttMs) {
  if (Number.isFinite(rttMs)) state.lastRtt = rttMs;
  markSent(msgId);
}

/** The server rejected a message (e.g. bad format). protocol.js stops resending it. */
function handleError(err) {
  const msgId = typeof err === "object" ? err?.msgId : null;
  if (msgId) markFailed(msgId);
  const text = typeof err === "string" ? err : err?.reason || err?.error || err?.body || "The server rejected a message.";
  hooks.onError?.(text);
}

/* ---------- browser events ---------- */

function addBrowserListeners() {
  // Wi-Fi came back: reconnect now instead of waiting for the timer.
  window.addEventListener("online", reconnectNow);

  // Wi-Fi went away: close, so we stop trusting a dead connection.
  window.addEventListener("offline", () => {
    if (running) P().disconnect();
  });

  // Phone screen turned back on / tab came back to the front.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden || !running) return;
    if (state.connection !== "online") reconnectNow();
    else fetchMissed(); // still connected: quick catch-up anyway
  });

  // Page restored from the browser's back/forward cache.
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) reconnectNow();
  });
}
