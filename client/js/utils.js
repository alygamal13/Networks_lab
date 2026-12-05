/**
 * utils.js
 * Small helpers used by several modules: time formatting, safe
 * localStorage access, DOM element creation and username checks.
 * (Message ids are created by protocol.js.)
 */

/** Format a timestamp (ms) as HH:MM for message bubbles. */
export function formatTime(ms) {
  if (!ms) return "";
  const d = new Date(ms);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/**
 * localStorage can throw (private mode, storage full), so every read/write
 * goes through these two helpers and fails quietly.
 */
export function loadJSON(storage, key, fallback) {
  try {
    const raw = storage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

export function saveJSON(storage, key, value) {
  try {
    if (value === null || value === undefined) storage.removeItem(key);
    else storage.setItem(key, JSON.stringify(value));
  } catch {
    /* ignore: the app still works, it just won't remember this */
  }
}

/**
 * Create a DOM element. Text is always set with textContent, never innerHTML,
 * so a message like "<img onerror=...>" shows as plain text instead of running.
 */
export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

/** Valid usernames: 1-20 chars, letters, digits, _ . - (no ":" because of "group:<id>" keys). */
export function isValidUsername(name) {
  return /^[A-Za-z0-9_.-]{1,20}$/.test(name);
}
