/*
 * protocol.js — Client side of our application-layer protocols (Fatema: F1, F3, F5).
 *
 * The UI (Zeina) talks ONLY to the functions below; it never touches the
 * WebSocket / HTTP directly. That way the UI does not care which protocol
 * is used, and switching protocol (F5) changes nothing in the UI code.
 *
 *   ChatProtocol.connect({ userId, protocol: "ws" })
 *   ChatProtocol.send({ to, groupId, body })      -> returns the new msgId
 *   ChatProtocol.on("message", fn)                -> fn(chatMessage)
 *   ChatProtocol.on("ack",     fn)                -> fn(msgId, rttMs)
 *   ChatProtocol.on("error",   fn)                -> fn(errorMessage)
 *   ChatProtocol.on("status",  fn)                -> fn("connecting" | "open" | "closed")
 *   ChatProtocol.disconnect()
 *
 * These function names are fixed in docs/decisions.md.
 * NOT done here on purpose (other members' tasks):
 *   - auto-reconnect + requesting missed messages  -> Zeina Z3
 *   - dropping duplicate incoming messages by msgId -> Zeina Z4
 *
 * Message format + ACK rules: docs/protocols.md
 */
(function (global) {
  "use strict";

  // ---- Constants (must match server/protocol.py) --------------------------
  const ACK_TIMEOUT_MS = 3000; // resend if no ack within 3 s
  const MAX_BODY_CHARS = 2000;

  // ---- State ---------------------------------------------------------------
  let userId = null;        // who we are (the "from" field)
  let protocolName = null;  // "ws" (P1) or "sse" (P2, not implemented yet)
  let ws = null;            // the WebSocket for P1

  // Messages sent but not yet acked: msgId -> { msg, firstSentAt, timer }
  // They are resent until the server acks them (this is what prevents loss).
  const pending = new Map();

  const handlers = { message: [], ack: [], error: [], status: [] };

  function emit(event, ...args) {
    for (const fn of handlers[event]) {
      try { fn(...args); } catch (e) { console.error(`[protocol] ${event} handler failed`, e); }
    }
  }

  // ---- Helpers -------------------------------------------------------------

  /*
   * New unique msgId (UUID v4).
   * crypto.randomUUID() only exists on HTTPS or localhost. Phones open the
   * app over plain http://<laptop-IP>, so we fall back to getRandomValues,
   * which works everywhere.
   */
  function newMsgId() {
    if (global.crypto && typeof global.crypto.randomUUID === "function") {
      return global.crypto.randomUUID();
    }
    const b = global.crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40; // version 4
    b[8] = (b[8] & 0x3f) | 0x80; // variant 10xx
    const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
  }

  /*
   * WebSocket address of the server: /ws/{username} (Aly's endpoint in
   * server/main.py). The username in the path tells the server who we are
   * (see docs/decisions.md). location.host = the laptop's IP:port that
   * served this page.
   */
  function buildWsUrl(user) {
    const scheme = global.location.protocol === "https:" ? "wss:" : "ws:";
    return `${scheme}//${global.location.host}/ws/${encodeURIComponent(user)}`;
  }

  // ---- Public API ----------------------------------------------------------

  function on(event, fn) {
    if (!handlers[event]) throw new Error(`unknown event: ${event}`);
    handlers[event].push(fn);
  }

  function connect(options) {
    userId = options.userId;
    protocolName = options.protocol || "ws";
    if (!userId) throw new Error("connect() needs a userId");

    if (protocolName === "ws") return connectWebSocket(options.url || buildWsUrl(userId));
    if (protocolName === "sse") throw new Error("Protocol 2 (HTTP + SSE) is not implemented yet (F2)");
    throw new Error(`unknown protocol: ${protocolName}`);
  }

  function disconnect() {
    if (ws) ws.close(1000, "client disconnect");
  }

  /*
   * Send a chat message. Exactly one of `to` (private) or `groupId` (group).
   * Returns the msgId so the UI can show the message as "sending" and later
   * mark it "delivered" when the matching ack arrives.
   */
  function send({ to = null, groupId = null, body }) {
    if ((to === null) === (groupId === null)) throw new Error("set exactly one of 'to' or 'groupId'");
    if (typeof body !== "string" || body.trim() === "") throw new Error("body must be non-empty text");
    if (body.length > MAX_BODY_CHARS) throw new Error(`body is over ${MAX_BODY_CHARS} characters`);

    // Encapsulation: always the same 7 fields (see docs/protocols.md).
    const msg = {
      msgId: newMsgId(),
      type: "chat",
      from: userId,
      to: to,
      groupId: groupId,
      timestamp: Date.now(),
      body: body,
    };
    pending.set(msg.msgId, { msg, firstSentAt: performance.now(), timer: null });
    transmit(msg.msgId); // if we are offline it stays pending and goes out on reconnect
    return msg.msgId;
  }

  function pendingCount() {
    return pending.size;
  }

  // ---- Protocol 1: WebSocket ----------------------------------------------

  function connectWebSocket(url) {
    emit("status", "connecting");
    ws = new WebSocket(url);

    ws.onopen = () => {
      emit("status", "open");
      // Anything not acked yet (sent while offline, or ack lost when the
      // connection dropped) is sent again now. Same msgId -> no duplicate.
      for (const msgId of pending.keys()) transmit(msgId);
    };

    ws.onmessage = (event) => handleIncoming(event.data);

    ws.onclose = () => {
      // Stop resend timers; pending messages are resent in the next onopen.
      for (const entry of pending.values()) clearTimeout(entry.timer);
      emit("status", "closed");
      // Reconnecting is Zeina's Z3; she can call connect() again from here.
    };

    ws.onerror = () => { /* onclose always follows; nothing extra to do */ };
  }

  /* Put one pending message on the wire and start its ack timer. */
  function transmit(msgId) {
    const entry = pending.get(msgId);
    if (!entry || !ws || ws.readyState !== WebSocket.OPEN) return;

    ws.send(JSON.stringify(entry.msg)); // one WebSocket frame = one message
    clearTimeout(entry.timer);
    entry.timer = setTimeout(() => transmit(msgId), ACK_TIMEOUT_MS); // no ack -> resend
  }

  /* Handle one message from the server. */
  function handleIncoming(raw) {
    let msg;
    try {
      msg = JSON.parse(raw);
    } catch (e) {
      console.warn("[protocol] ignored non-JSON message from server", raw);
      return;
    }

    if (msg.type === "ack") {
      const entry = pending.get(msg.msgId);
      if (!entry) return; // ack for something already acked (a resend) -> ignore
      clearTimeout(entry.timer);
      pending.delete(msg.msgId);
      // Round-trip time from first send to ack: useful for the F6 comparison.
      emit("ack", msg.msgId, Math.round(performance.now() - entry.firstSentAt));
    } else if (msg.type === "chat") {
      emit("message", msg);
    } else if (msg.type === "error") {
      // The server rejected this message: resending would fail again.
      const entry = msg.msgId ? pending.get(msg.msgId) : null;
      if (entry) {
        clearTimeout(entry.timer);
        pending.delete(msg.msgId);
      }
      emit("error", msg);
    } else {
      console.warn("[protocol] unknown message type", msg.type);
    }
  }

  global.ChatProtocol = { connect, disconnect, send, on, pendingCount, newMsgId };
})(window);
