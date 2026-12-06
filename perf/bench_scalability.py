"""
bench_scalability.py — Server scalability test (Aly, A6).

Question it answers:
    "How does message latency change as more clients are connected at once?"
    (spec metric: Scalability — performance under varying numbers of active
    connections)

How it works:
  1. Starts OUR real server (server/main.py) inside this script, on port 8001,
     with a throw-away database, so your real chat.db is never touched.
  2. For each client count N in CLIENT_COUNTS, it opens N WebSocket clients
     (Protocol 1). Each client sends MESSAGES_PER_CLIENT chat messages to the
     next client in a ring (client 0 -> 1 -> ... -> N-1 -> 0), all at the same time.
  3. Latency of one message = time it ARRIVES at the receiver minus time it was
     SENT. Sender and receiver run in this same process, so they share one
     clock and the numbers are exact.
  4. Prints a table and saves it to perf/results_scalability.csv and .md.

What it does NOT measure: Wi-Fi. Everything runs on the laptop (loopback), so
this isolates the SERVER's work (checking, saving to SQLite, routing, ACK).
Wi-Fi latency is measured with phones using client/perf.html.

Run (from the repo root, with the .venv active), or press ▶ in VS Code:
    python perf/bench_scalability.py
"""

import asyncio
import csv
import json
import os
import statistics
import sys
import tempfile
import threading
import time
import uuid

import uvicorn
import websockets

# --- Settings you can change -------------------------------------------------
CLIENT_COUNTS = [1, 2, 4, 8, 16]   # how many clients are connected at once
MESSAGES_PER_CLIENT = 50           # messages each client sends per run
SEND_GAP_SECONDS = 0.02            # pause between one client's messages (20 ms)
PORT = 8001                        # not 8000, so it never clashes with the real server

# --- Use our real server code, but with a temporary database -----------------
HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.join(os.path.dirname(HERE), "server")
sys.path.insert(0, SERVER_DIR)

import db  # noqa: E402  (must be imported BEFORE main, to redirect the DB)

db.DB_PATH = os.path.join(tempfile.mkdtemp(), "bench.db")
import main  # noqa: E402  -> main.py creates the app and the tables in bench.db


def start_server() -> None:
    """Run the FastAPI app in a background thread (like `python main.py`)."""
    config = uvicorn.Config(main.app, host="127.0.0.1", port=PORT, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):                      # wait up to 5 s for it to start
        if server.started:
            return
        time.sleep(0.1)
    raise RuntimeError("server did not start")


def chat_message(sender: str, receiver: str, run_id: str, k: int) -> dict:
    """A message in our 7-field format (docs/protocols.md)."""
    return {
        "msgId": str(uuid.uuid4()),
        "type": "chat",
        "from": sender,                      # the server overwrites this anyway
        "to": receiver,
        "groupId": None,
        "timestamp": int(time.time() * 1000),
        "body": f"bench {run_id} #{k}",
    }


async def run_once(n_clients: int) -> list:
    """Connect n_clients, let each send MESSAGES_PER_CLIENT messages; return latencies (ms)."""
    run_id = uuid.uuid4().hex[:6]
    names = [f"bench{run_id}_{i}" for i in range(n_clients)]
    sent_at = {}       # msgId -> time it was sent (perf_counter, seconds)
    latencies = []     # milliseconds
    expected = n_clients * MESSAGES_PER_CLIENT
    all_received = asyncio.Event()

    sockets = [await websockets.connect(f"ws://127.0.0.1:{PORT}/ws/{n}") for n in names]

    async def reader(ws):
        # Every client reads its own socket: "chat" = a message for me, "ack" = ignore.
        async for raw in ws:
            msg = json.loads(raw)
            if msg["type"] == "chat" and msg["msgId"] in sent_at:
                latencies.append((time.perf_counter() - sent_at[msg["msgId"]]) * 1000)
                if len(latencies) == expected:
                    all_received.set()

    async def sender(i, ws):
        receiver = names[(i + 1) % n_clients]   # ring; with 1 client it sends to itself
        for k in range(MESSAGES_PER_CLIENT):
            msg = chat_message(names[i], receiver, run_id, k)
            sent_at[msg["msgId"]] = time.perf_counter()
            await ws.send(json.dumps(msg))
            await asyncio.sleep(SEND_GAP_SECONDS)

    readers = [asyncio.create_task(reader(ws)) for ws in sockets]
    await asyncio.gather(*(sender(i, ws) for i, ws in enumerate(sockets)))
    try:
        await asyncio.wait_for(all_received.wait(), timeout=30)
    except asyncio.TimeoutError:
        print(f"  warning: only {len(latencies)}/{expected} messages arrived")
    for ws in sockets:
        await ws.close()
    for t in readers:
        t.cancel()
    return latencies


def percentile(values: list, p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))]


async def main_async() -> None:
    rows = []
    print(f"\nScalability test: {MESSAGES_PER_CLIENT} messages per client, "
          f"one every {int(SEND_GAP_SECONDS * 1000)} ms\n")
    print(f"{'clients':>7} | {'messages':>8} | {'avg ms':>7} | {'median':>7} | {'p95':>7} | {'max':>7}")
    print("-" * 60)
    for n in CLIENT_COUNTS:
        lat = await run_once(n)
        row = {
            "clients": n,
            "messages": len(lat),
            "avg_ms": round(statistics.mean(lat), 2),
            "median_ms": round(statistics.median(lat), 2),
            "p95_ms": round(percentile(lat, 95), 2),
            "max_ms": round(max(lat), 2),
        }
        rows.append(row)
        print(f"{n:>7} | {row['messages']:>8} | {row['avg_ms']:>7} | "
              f"{row['median_ms']:>7} | {row['p95_ms']:>7} | {row['max_ms']:>7}")

    # Save results next to this script, ready to paste into the report.
    with open(os.path.join(HERE, "results_scalability.csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    with open(os.path.join(HERE, "results_scalability.md"), "w") as f:
        f.write("| Clients | Messages | Avg (ms) | Median (ms) | p95 (ms) | Max (ms) |\n")
        f.write("|---|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['clients']} | {r['messages']} | {r['avg_ms']} | "
                    f"{r['median_ms']} | {r['p95_ms']} | {r['max_ms']} |\n")
    print("\nSaved: perf/results_scalability.csv and perf/results_scalability.md\n")


if __name__ == "__main__":
    start_server()
    asyncio.run(main_async())
