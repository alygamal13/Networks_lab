"""
bench_groups.py - Extra feature comparison: group chat with 2 vs 4 members
(Habiba, H5).

Question it answers:
    "How much slower and heavier is a group message when the group is bigger?"

    One group message is sent ONCE by the sender, but the server must push a
    copy to EVERY other member (fan-out in main.route_message). So with 4
    members the server sends 3 copies instead of 1.

How it works:
  1. Starts OUR real server (server/main.py) inside this script, on port 8003,
     with a throw-away database, so your real chat.db is never touched.
  2. For each group size in GROUP_SIZES it creates a group, connects every
     member over Protocol 1 (WebSocket) and lets member 0 send N_MESSAGES
     group messages, ONE AT A TIME (the next one only after every member has
     the previous one AND the ack came back), so messages never queue.
  3. For every message it measures (sender and members run in this same
     process, so they share one clock and the numbers are exact):
       - delivery latency : sent -> arrives at ONE member (average over members)
       - all-members time : sent -> the LAST member has it
       - ack latency      : sent -> sender gets the ack (the server acks only
                            AFTER delivering to everyone, see main.py step 4)
  4. Bytes: read from the server's own counters (server/metrics.py, H4):
     bytes the server received and sent per group message.
  5. Prints a table and saves perf/results_groups.csv + .md and, if
     matplotlib is installed, perf/groups_latency.png.

What it does NOT measure: Wi-Fi. Everything runs on the laptop (loopback),
so the difference comes from the SERVER's fan-out work only.

Run (from the repo root, with the .venv active):
    python perf/bench_groups.py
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
GROUP_SIZES = [2, 4]   # members per group (plan H5: "group with 2 vs 4 members")
N_MESSAGES = 50        # group messages sent per group size
PORT = 8003            # not 8000, so it never clashes with the real server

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


def group_message(sender: str, group_id: str, k: int) -> dict:
    """A group message in our 7-field format: groupId set, "to" = null."""
    return {
        "msgId": str(uuid.uuid4()),
        "type": "chat",
        "from": sender,
        "to": None,
        "groupId": group_id,
        "timestamp": int(time.time() * 1000),
        "body": f"group bench #{k}",
    }


async def run_once(n_members: int) -> dict:
    """One group of n_members; member 0 sends N_MESSAGES. Returns the results row."""
    run_id = uuid.uuid4().hex[:6]
    names = [f"g{run_id}_{i}" for i in range(n_members)]
    group_id = f"bench_{run_id}"
    db.create_group(group_id, f"bench {n_members}", names)

    sockets = [await websockets.connect(f"ws://127.0.0.1:{PORT}/ws/{n}") for n in names]
    sender_ws, member_ws = sockets[0], sockets[1:]

    sent_at = 0.0
    arrivals = []                 # perf_counter time of each member's copy
    ack_at = None
    done = asyncio.Event()        # set when every member has it AND the ack came

    def check_done():
        if len(arrivals) == len(member_ws) and ack_at is not None:
            done.set()

    async def member_reader(ws):
        async for raw in ws:
            if json.loads(raw)["type"] == "chat":
                arrivals.append(time.perf_counter())
                check_done()

    async def sender_reader(ws):
        nonlocal ack_at
        async for raw in ws:
            if json.loads(raw)["type"] == "ack":
                ack_at = time.perf_counter()
                check_done()

    readers = [asyncio.create_task(member_reader(ws)) for ws in member_ws]
    readers.append(asyncio.create_task(sender_reader(sender_ws)))

    delivery, all_members, acks = [], [], []
    before = main.stats.snapshot(0)["totals"]

    for k in range(N_MESSAGES):
        arrivals.clear()
        ack_at = None
        done.clear()
        sent_at = time.perf_counter()
        await sender_ws.send(json.dumps(group_message(names[0], group_id, k)))
        await asyncio.wait_for(done.wait(), timeout=10)
        delivery.extend((t - sent_at) * 1000 for t in arrivals)
        all_members.append((max(arrivals) - sent_at) * 1000)
        acks.append((ack_at - sent_at) * 1000)

    after = main.stats.snapshot(0)["totals"]

    for t in readers:
        t.cancel()
    for ws in sockets:
        await ws.close()

    return {
        "members": n_members,
        "messages": N_MESSAGES,
        "copies_per_msg": n_members - 1,
        "delivery_avg_ms": round(statistics.mean(delivery), 2),
        "all_members_avg_ms": round(statistics.mean(all_members), 2),
        "ack_avg_ms": round(statistics.mean(acks), 2),
        "bytes_in_per_msg": round((after["bytesIn"] - before["bytesIn"]) / N_MESSAGES),
        "bytes_out_per_msg": round((after["bytesOut"] - before["bytesOut"]) / N_MESSAGES),
    }


HEADERS = ["Members", "Messages", "Copies / msg", "Delivery avg (ms)",
           "All members avg (ms)", "Ack avg (ms)", "Bytes in / msg", "Bytes out / msg"]


def save(rows: list) -> None:
    """Save the results next to this script, ready to paste into the report."""
    with open(os.path.join(HERE, "results_groups.csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    with open(os.path.join(HERE, "results_groups.md"), "w") as f:
        f.write("| " + " | ".join(HEADERS) + " |\n")
        f.write("|" + "---|" * len(HEADERS) + "\n")
        for r in rows:
            f.write("| " + " | ".join(str(v) for v in r.values()) + " |\n")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed: skipped the chart")
        return
    labels = [f"{r['members']} members" for r in rows]
    x = range(len(rows))
    w = 0.27
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.bar([i - w for i in x], [r["delivery_avg_ms"] for r in rows], w, label="to one member")
    ax.bar(list(x), [r["all_members_avg_ms"] for r in rows], w, label="to all members")
    ax.bar([i + w for i in x], [r["ack_avg_ms"] for r in rows], w, label="ack to sender")
    ax.set_xticks(list(x))
    ax.set_xticklabels(labels)
    ax.set_ylabel("average latency (ms)")
    ax.set_title("Group message latency: 2 vs 4 members")
    ax.legend(frameon=False, fontsize=8, ncol=3, loc="upper center",
              bbox_to_anchor=(0.5, -0.12))
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(os.path.join(HERE, "groups_latency.png"), dpi=150)
    print("Saved: perf/groups_latency.png")


async def main_async() -> None:
    print(f"\nGroup test: {N_MESSAGES} group messages per size, one at a time\n")
    rows = []
    for n in GROUP_SIZES:
        await run_once(n)                    # warm-up run, not counted
        rows.append(await run_once(n))
    print(" | ".join(HEADERS))
    for r in rows:
        print(" | ".join(str(v) for v in r.values()))
    save(rows)
    print("Saved: perf/results_groups.csv and perf/results_groups.md\n")


if __name__ == "__main__":
    start_server()
    asyncio.run(main_async())
