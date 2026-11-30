# Real-Time Client-Server Messaging System
CSEN 503 — Winter 2026

**Team:** Fatema · Aly · Zeina · Habiba

A WhatsApp-style chat app on a local Wi-Fi network: one laptop runs the
server, each team member's phone is a client (a mobile web page).

---

## How to run
1. Install Python 3.10+.
2. From the repo root, create a virtual environment and install the libraries:
   ```
   python3 -m venv .venv
   source .venv/bin/activate          # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. `cd server` then `python main.py`
4. The server prints its address, e.g. `http://192.168.1.5:8000`.
   Open it on a phone connected to the **same Wi-Fi**.

**If the phone can't connect:**
- macOS: click **Allow** when asked "accept incoming network connections",
  or check System Settings → Network → Firewall → Options.
  Windows: allow Python on *Private* networks.
- Campus Wi-Fi may block device-to-device traffic → use a phone hotspot.

## Repository structure
```
/server   Python server (FastAPI + SQLite)
/client   HTML/CSS/JS web client opened on the phones
/docs     Design document (PDF)
/perf     Performance test scripts and results
```

---

## 1. Network / Link layer  *(Aly)*
- TODO

## 2. Transport layer  *(Aly)*
- TODO

## 3. Application layer protocols  *(Fatema)*
- TODO: Protocol 1 — WebSocket + custom JSON
- TODO: Protocol 2 — HTTP POST + SSE / long-polling

## 4. Client design and offline sync  *(Zeina)*
- TODO

## 5. Additional features  *(Habiba)*
- TODO: User registration + persistent history
- TODO: Group chat

## 6. Performance evaluation  *(Aly, Fatema, Habiba)*
- TODO: Metric 1 —
- TODO: Metric 2 —
- TODO: Metric 3 —
