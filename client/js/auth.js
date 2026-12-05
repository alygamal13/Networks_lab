/**
 * auth.js
 * Login / register screen (Z5, UI side) and remembering who is logged in.
 *
 * The session is saved in sessionStorage (per browser tab) AND localStorage
 * (survives closing the browser). Reading sessionStorage first means two
 * tabs on one laptop can be logged in as two different users for testing,
 * while a phone still stays logged in after the browser is closed.
 */

import { loadJSON, saveJSON, isValidUsername } from "./utils.js";

const KEY = "chat-session";

export function getSavedSession() {
  return loadJSON(sessionStorage, KEY, null) || loadJSON(localStorage, KEY, null);
}

export function saveSession(session) {
  saveJSON(sessionStorage, KEY, session);
  saveJSON(localStorage, KEY, session);
}

export function clearSession() {
  saveJSON(sessionStorage, KEY, null);
  saveJSON(localStorage, KEY, null);
}

/**
 * Wire up the login form.
 * api: object with login() and register() (real server or mock)
 * onLoggedIn: called with { username, token } after success
 */
export function setupLoginForm({ api, onLoggedIn }) {
  const form = document.getElementById("login-form");
  const userInput = document.getElementById("login-username");
  const passInput = document.getElementById("login-password");
  const loginBtn = document.getElementById("login-btn");
  const registerBtn = document.getElementById("register-btn");
  const errorBox = document.getElementById("login-error");

  function showError(text) {
    errorBox.textContent = text;
    errorBox.hidden = !text;
  }

  async function submit(action) {
    const username = userInput.value.trim();
    const password = passInput.value;

    // Check input on the phone first so obvious mistakes don't need a round trip.
    if (!isValidUsername(username)) {
      return showError("Username: 1-20 letters, numbers, _ . or -");
    }
    if (action === "register" && password.length < 4) {
      return showError("Password needs at least 4 characters.");
    }
    if (!password) return showError("Enter your password.");

    showError("");
    loginBtn.disabled = registerBtn.disabled = true;
    try {
      const result =
        action === "register"
          ? await api.register(username, password)
          : await api.login(username, password);
      passInput.value = "";
      onLoggedIn({ username: result?.username || username, token: result?.token });
    } catch (err) {
      // 404/405/501 = the server has no login endpoint yet (still being
      // built). Continue with just the username, which is all protocol.js needs.
      if ([404, 405, 501].includes(err.status)) {
        passInput.value = "";
        onLoggedIn({ username });
        return;
      }
      showError(err.message);
    } finally {
      loginBtn.disabled = registerBtn.disabled = false;
    }
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault(); // stay on the page, don't reload
    submit("login");
  });
  registerBtn.addEventListener("click", () => submit("register"));

  return { showError };
}
