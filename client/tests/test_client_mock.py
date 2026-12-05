"""
test_client_mock.py
End-to-end test of the client in mock mode: two users in two browser tabs.

Run:  python client/tests/test_client_mock.py
Needs: pip install playwright && python -m playwright install chromium
Screenshots go to client/tests/shots/.
"""
import json
import os
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)              # the client folder
PORT = 8765
URL = f"http://localhost:{PORT}/?mock"
SHOTS = os.path.join(HERE, "shots")
os.makedirs(SHOTS, exist_ok=True)

server = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--directory", ROOT],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1)

errors = []
results = []

def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))

def msgs(page):
    return page.evaluate("""() => [...document.querySelectorAll('#messages .msg')].map(li => ({
        text: li.querySelector('.body').textContent,
        mine: li.classList.contains('mine'),
        status: li.querySelector('.meta .pending') ? 'pending' : (li.querySelector('.meta .sent') ? 'sent' : 'recv')
    }))""")

def texts(page):
    return [m["text"] for m in msgs(page)]

def wait_until(fn, timeout=10, step=0.2):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False

def register(page, user, pw="pass1234"):
    page.goto(URL)
    page.wait_for_timeout(500)
    if page.is_visible("#main"):
        page.click("#logout-btn")
        page.wait_for_timeout(200)
    page.fill("#login-username", user)
    page.fill("#login-password", pw)
    page.click("#register-btn")
    page.wait_for_selector("#main:not([hidden])")

def open_chat(page, key):
    if page.is_visible("#chat-view") and page.evaluate("() => window.innerWidth") < 760:
        page.click("#back-btn")
        page.wait_for_timeout(200)
    page.wait_for_selector(f'.chat-row[data-key="{key}"]', timeout=8000)
    page.click(f'.chat-row[data-key="{key}"]')
    page.wait_for_selector("#chat-view:not([hidden])")

def send(page, text):
    page.fill("#message-input", text)
    page.press("#message-input", "Enter")

def set_mock(page, which, on):
    page.evaluate("() => document.querySelector('.mock-panel').open = true")
    box = page.locator(f"#mock-{which}")
    if box.is_checked() != on:
        box.click()
    page.evaluate("() => document.querySelector('.mock-panel').open = false")

with sync_playwright() as p:
    try:
        browser = p.chromium.launch()
    except Exception:
        browser = p.chromium.launch(channel="chrome")  # fall back to installed Google Chrome
    ctx = browser.new_context(viewport={"width": 390, "height": 760}, device_scale_factor=2)
    A = ctx.new_page()
    B = ctx.new_page()
    for name, pg in (("A", A), ("B", B)):
        pg.on("console", lambda m, n=name: m.type == "error" and errors.append(f"{n}: {m.text}"))
        pg.on("pageerror", lambda e, n=name: errors.append(f"{n} pageerror: {e}"))

    # Login screen screenshot
    A.goto(URL)
    A.evaluate("() => { localStorage.clear(); sessionStorage.clear(); }")
    A.goto(URL)
    A.wait_for_selector("#login-screen:not([hidden])")
    A.screenshot(path=f"{SHOTS}/01-login.png")

    # bad username validation
    A.fill("#login-username", "bad name!")
    A.fill("#login-password", "x")
    A.click("#login-btn")
    check("invalid username rejected", A.is_visible("#login-error"))

    register(A, "alice")
    register(B, "bob")
    check("both logged in", A.inner_text("#me-name") == "alice" and B.inner_text("#me-name") == "bob")
    check("A online", wait_until(lambda: "Online" in A.inner_text("#conn-status")))

    # 1. basic send/receive
    open_chat(A, "bob")
    send(A, "hello bob")
    check("A sees tick", wait_until(lambda: msgs(A) and msgs(A)[-1]["status"] == "sent"))
    check("B unread badge", wait_until(lambda: B.locator('.chat-row[data-key="alice"] .badge').inner_text() == "1"))
    B.screenshot(path=f"{SHOTS}/02-list-unread.png")
    open_chat(B, "alice")
    check("B received hello", wait_until(lambda: texts(B) == ["hello bob"]))
    send(B, "hi alice")
    check("A got reply", wait_until(lambda: texts(A) == ["hello bob", "hi alice"]))

    # 2. B offline, A sends 3, B back
    set_mock(B, "offline", True)
    check("B shows offline", wait_until(lambda: "Offline" in B.inner_text("#conn-status") or "Connecting" in B.inner_text("#conn-status")))
    for i in range(1, 4):
        send(A, f"missed {i}")
        A.wait_for_timeout(100)
    A.wait_for_timeout(800)
    check("B did not get them while offline", "missed 1" not in texts(B))
    set_mock(B, "offline", False)
    t0 = time.time()
    ok = wait_until(lambda: texts(B)[-3:] == ["missed 1", "missed 2", "missed 3"], timeout=6)
    check("B synced 3 missed msgs in order", ok, f"{texts(B)}")
    print(f"     sync took {time.time()-t0:.2f}s after reconnect")
    check("no dupes on B after sync", len(texts(B)) == len(set(texts(B))), str(texts(B)))

    # 3. B sends while offline
    set_mock(B, "offline", True)
    B.wait_for_timeout(400)
    send(B, "sent while offline")
    B.wait_for_timeout(300)
    check("offline msg pending", msgs(B)[-1]["status"] == "pending")
    check("banner shows waiting", "1 message" in B.inner_text("#conn-banner"))
    B.screenshot(path=f"{SHOTS}/03-offline-pending.png")
    set_mock(B, "offline", False)
    check("offline msg ticked after reconnect", wait_until(lambda: msgs(B)[-1]["status"] == "sent"))
    check("A got offline msg once", wait_until(lambda: texts(A).count("sent while offline") == 1))

    # 4. flaky network: loss, lost acks, duplicates
    set_mock(A, "flaky", True)
    set_mock(B, "flaky", True)
    for i in range(8):
        send(A, f"A{i}")
        send(B, f"B{i}")
        A.wait_for_timeout(120)
    A.wait_for_timeout(7000)  # protocol.js resends every 3 s: two rounds while flaky
    set_mock(A, "flaky", False)
    set_mock(B, "flaky", False)
    allA = wait_until(lambda: all(m["status"] != "pending" for m in msgs(A)), timeout=20)
    allB = wait_until(lambda: all(m["status"] != "pending" for m in msgs(B)), timeout=20)
    check("flaky: all A msgs eventually ticked", allA)
    check("flaky: all B msgs eventually ticked", allB)
    expected = {f"A{i}" for i in range(8)} | {f"B{i}" for i in range(8)}
    # The other side may still need a sync: force one by toggling offline quickly
    for pg in (A, B):
        set_mock(pg, "offline", True); pg.wait_for_timeout(200); set_mock(pg, "offline", False)
    wait_until(lambda: expected <= set(texts(A)) and expected <= set(texts(B)), timeout=8)
    check("flaky: A has all 16", expected <= set(texts(A)), str(sorted(expected - set(texts(A)))))
    check("flaky: B has all 16", expected <= set(texts(B)), str(sorted(expected - set(texts(B)))))
    check("flaky: no dupes on A", len(texts(A)) == len(set(texts(A))))
    check("flaky: no dupes on B", len(texts(B)) == len(set(texts(B))))
    check("same order on both phones", texts(A) == texts(B), f"\nA={texts(A)}\nB={texts(B)}")

    # 5. reload keeps history, no dupes
    before = texts(B)
    B.reload()
    B.wait_for_selector("#main:not([hidden])")
    open_chat(B, "alice")
    check("history after reload", wait_until(lambda: texts(B) == before), f"{texts(B)} vs {before}")

    # 7. XSS
    send(A, "<img src=x onerror=window.__xss=1>")
    wait_until(lambda: "<img src=x onerror=window.__xss=1>" in texts(B))
    check("html shown as text, not run", B.evaluate("() => window.__xss") is None and "<img src=x onerror=window.__xss=1>" in texts(B))

    # 8. group chat
    A.click("#back-btn")
    A.click("#new-group-btn")
    A.fill("#group-name", "Networks team")
    A.check('#group-members input[value="bob"]')
    A.screenshot(path=f"{SHOTS}/04-new-group.png")
    A.click('#group-form button[type="submit"]')
    A.wait_for_selector("#chat-view:not([hidden])")
    check("A in group chat", A.inner_text("#chat-title") == "Networks team")
    send(A, "hi team")
    check("B sees group", wait_until(lambda: B.locator('.chat-row[data-key="group:1"]').count() == 1))
    open_chat(B, "group:1")
    check("B got group msg", wait_until(lambda: texts(B) == ["hi team"]))
    check("sender label shown", B.locator("#messages .sender").first.inner_text() == "alice")
    send(B, "hey from bob")
    check("A got group reply", wait_until(lambda: texts(A) == ["hi team", "hey from bob"]))
    B.screenshot(path=f"{SHOTS}/05-group-chat.png")

    # 9. protocol switch mid-chat
    count_before = len(texts(A))
    A.click("#back-btn")
    A.select_option("#protocol-select", "sse")
    check("A online on protocol 2", wait_until(lambda: "HTTP + SSE" in A.inner_text("#conn-status") and "Online" in A.inner_text("#conn-status")))
    A.wait_for_timeout(600)
    check("no dupes after switch", len(texts(A)) == count_before, f"{texts(A)}")
    open_chat(A, "group:1")
    send(A, "via protocol 2")
    check("B got msg via protocol 2", wait_until(lambda: texts(B)[-1] == "via protocol 2"))

    # 9b. offline sync and flaky network on Protocol 2 (HTTP POST + SSE)
    B.click("#back-btn")
    B.select_option("#protocol-select", "sse")
    check("B online on protocol 2", wait_until(lambda: "HTTP + SSE" in B.inner_text("#conn-status") and "Online" in B.inner_text("#conn-status")))
    open_chat(B, "group:1")
    set_mock(B, "offline", True)
    B.wait_for_timeout(500)
    for i in range(1, 4):
        send(A, f"sse missed {i}")
        A.wait_for_timeout(100)
    A.wait_for_timeout(800)
    check("SSE: B did not get them while offline", "sse missed 1" not in texts(B))
    send(B, "sse sent offline")
    B.wait_for_timeout(300)
    check("SSE: offline msg pending", msgs(B)[-1]["status"] == "pending")
    set_mock(B, "offline", False)
    t0 = time.time()
    ok = wait_until(lambda: ["sse missed 1", "sse missed 2", "sse missed 3"] == [t for t in texts(B) if t.startswith("sse missed")], timeout=8)
    check("SSE: B synced 3 missed msgs in order", ok, f"{texts(B)}")
    print(f"     SSE sync took {time.time()-t0:.2f}s after reconnect")
    check("SSE: offline msg ticked", wait_until(lambda: all(m["status"] == "sent" for m in msgs(B) if m["mine"])))
    check("SSE: A got offline msg once", wait_until(lambda: texts(A).count("sse sent offline") == 1))
    set_mock(A, "flaky", True)
    set_mock(B, "flaky", True)
    for i in range(5):
        send(A, f"sA{i}")
        send(B, f"sB{i}")
        A.wait_for_timeout(120)
    A.wait_for_timeout(5000)
    set_mock(A, "flaky", False)
    set_mock(B, "flaky", False)
    check("SSE flaky: all ticked", wait_until(lambda: all(m["status"] == "sent" for pg in (A, B) for m in msgs(pg) if m["mine"]), timeout=20))
    exp2 = {f"sA{i}" for i in range(5)} | {f"sB{i}" for i in range(5)}
    for pg in (A, B):
        set_mock(pg, "offline", True); pg.wait_for_timeout(300); set_mock(pg, "offline", False)
    wait_until(lambda: exp2 <= set(texts(A)) and exp2 <= set(texts(B)), timeout=10)
    check("SSE flaky: both have all 10", exp2 <= set(texts(A)) and exp2 <= set(texts(B)),
          f"A missing {sorted(exp2 - set(texts(A)))} B missing {sorted(exp2 - set(texts(B)))}")
    check("SSE flaky: no dupes", len(texts(A)) == len(set(texts(A))) and len(texts(B)) == len(set(texts(B))))
    check("round-trip time shown", " ms" in A.inner_text("#conn-status"), A.inner_text("#conn-status"))

    # 9c. "start a chat" box
    B.click("#back-btn")
    B.fill("#start-chat-input", "alice")
    B.press("#start-chat-input", "Enter")
    check("start-chat box opens chat", wait_until(lambda: B.is_visible("#chat-view") and B.inner_text("#chat-title") == "alice"))

    # 10. logout + login
    A.click("#back-btn")
    A.click("#logout-btn")
    check("back at login", A.is_visible("#login-screen"))
    A.fill("#login-username", "alice")
    A.fill("#login-password", "wrong")
    A.click("#login-btn")
    check("wrong password error", wait_until(lambda: "Wrong" in A.inner_text("#login-error")))
    A.fill("#login-password", "pass1234")
    A.click("#login-btn")
    A.wait_for_selector("#main:not([hidden])")
    open_chat(A, "group:1")
    check("history after re-login", wait_until(lambda: "via protocol 2" in texts(A)),
          f"title={A.inner_text('#chat-title')} conn={A.inner_text('#conn-status')} msgs={texts(A)} "
          + json.dumps(A.evaluate("""async () => { const m = await import('/js/state.js'); const s = m.state;
              return { open: s.openChat, me: s.me, lastSeq: s.lastSeq, seen: s.seen.size,
                       chats: [...s.chats].map(([k, v]) => [k, v.length]), groups: [...s.groups.keys()],
                       visible: !document.getElementById('chat-view').hidden }; }""")))

    # screenshots: chat on phone, desktop layout
    open_chat(A, "bob")
    A.wait_for_timeout(400)
    A.screenshot(path=f"{SHOTS}/06-chat-phone.png")
    A.set_viewport_size({"width": 1100, "height": 700})
    A.wait_for_timeout(400)
    A.screenshot(path=f"{SHOTS}/07-desktop.png")

    browser.close()

server.terminate()
print("\nconsole errors:", json.dumps(errors, indent=1) if errors else "none")
failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
