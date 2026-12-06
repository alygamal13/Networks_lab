"""
bench_protocols.py — Protocol 1 vs Protocol 2 comparison (Fatema, F6).

Question it answers:
    "Which of our two application-layer protocols is faster, and which one
     puts more bytes on the network for the same chat message?"

    Protocol 1 (P1): WebSocket — send AND receive on one open connection.
    Protocol 2 (P2): HTTP POST to send (the HTTP response is the ack)
                     + one SSE stream (GET /events) to receive.

How it works:
  1. Starts OUR real server (server/main.py) inside this script, on port 8002,
     with a throw-away database, so your real chat.db is never touched.
  2. For each protocol and each message size, user A sends N_MESSAGES private
     messages to user B, ONE AT A TIME (the next one only after the previous
     one was acked and delivered), so messages never queue behind each other.
  3. For every message it measures:
       - ack latency:      A sends  -> A gets the ack
                           (P1: the "ack" message on A's WebSocket,
                            P2: the HTTP response to the POST)
       - delivery latency: A sends  -> the message arrives at B
                           (P1: on B's WebSocket, P2: on B's SSE stream)
     A and B run in this same process, so they share one clock: exact numbers.
  4. It also counts the APPLICATION-LAYER bytes of each message:
       - P1: WebSocket frame header + JSON text
       - P2: HTTP request line + headers + JSON body (send),
             HTTP status line + headers + ack JSON (ack),
             SSE event text + chunk framing (delivery)
     TCP/IP headers are NOT counted (they are the same per packet for both).
  5. Prints the tables, saves perf/results_protocols.csv + .md and, if
     matplotlib is installed, perf/protocols_latency.png + protocols_bytes.png.

What it does NOT measure: Wi-Fi. Everything runs on the laptop (loopback), so
the difference you see comes from the PROTOCOLS themselves, not from the radio.

Note on P2 header size: this script uses the httpx library, which sends very
few headers. A phone's browser also sends User-Agent, Accept, Origin, Referer,
Accept-Language... so on a real phone P2's overhead is even LARGER. These
numbers are a lower bound for P2.

Run (from the repo root, with the .venv active):
    pip install httpx matplotlib      # once
    python perf/bench_protocols.py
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

import httpx
import uvicorn
import websockets

# --- Settings you can change -------------------------------------------------
N_MESSAGES = 100          # measured messages per protocol and size
WARMUP = 5                # extra first messages that are NOT measured (connections warming up)
BODY_SIZES = [20, 1000]   # chat text length in characters: a short and a long message
PORT = 8002               # not 8000/8001, so it never clashes with the real server or Aly's bench
TIMEOUT = 5               # seconds to wait for an ack / a delivery before giving up

# --- Use our real server code, but with a temporary database -----------------
HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.join(os.path.dirname(HERE), "server")
sys.path.insert(0, SERVER_DIR)

import db  # noqa: E402  (must be imported BEFORE main, to redirect the DB)

db.DB_PATH = os.path.join(tempfile.mkdtemp(), "bench_protocols.db")
import main  # noqa: E402  -> main.py creates the app and the tables in the temp DB

BASE = f"127.0.0.1:{PORT}"


def start_server() -> None:
    """Run the FastAPI app in a background thread (like `python main.py`)."""
    config = uvicorn.Config(main.app, host="127.0.0.1", port=PORT, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):  # wait up to 5 s for it to start
        if server.started:
            return
        time.sleep(0.1)
    raise RuntimeError("server did not start")


# --- Helpers -------------------------------------------------------------------

def chat_message(sender: str, receiver: str, body: str) -> dict:
    """A private chat message in our 7-field format (docs/protocols.md)."""
    return {
        "msgId": str(uuid.uuid4()),
        "type": "chat",
        "from": sender,
        "to": receiver,
        "groupId": None,
        "timestamp": int(time.time() * 1000),
        "body": body,
    }


def encode(msg: dict) -> str:
    """Same compact JSON as server/protocol.py encode()."""
    return json.dumps(msg, separators=(",", ":"), ensure_ascii=False)


def ws_frame_header(payload_len: int, masked: bool) -> int:
    """Bytes a WebSocket frame adds in front of its payload (RFC 6455).

    2 bytes base; +2 if the payload is 126..65535 bytes, +8 if bigger;
    +4 for the masking key, which every client -> server frame must have.
    """
    size = 2
    if payload_len >= 65536:
        size += 8
    elif payload_len >= 126:
        size += 2
    if masked:
        size += 4
    return size


def http_request_bytes(req: httpx.Request) -> int:
    """Request line + headers + empty line + body, as sent over HTTP/1.1."""
    line = f"{req.method} {req.url.raw_path.decode()} HTTP/1.1\r\n"
    headers = sum(len(k) + len(v) + 4 for k, v in req.headers.raw)  # "k: v\r\n"
    return len(line.encode()) + headers + 2 + len(req.content)


def http_response_bytes(resp: httpx.Response) -> int:
    """Status line + headers + empty line + body, as received over HTTP/1.1."""
    line = f"HTTP/1.1 {resp.status_code} {resp.reason_phrase}\r\n"
    headers = sum(len(k) + len(v) + 4 for k, v in resp.headers.raw)
    return len(line.encode()) + headers + 2 + len(resp.content)


def chunk_overhead(n: int) -> int:
    """The SSE stream uses chunked transfer encoding: '<size in hex>\\r\\n' ... '\\r\\n'."""
    return len(format(n, "x")) + 4


def percentile(values: list, p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))]


def new_users() -> tuple:
    run = uuid.uuid4().hex[:6]
    return f"f6{run}_a", f"f6{run}_b"


# --- Protocol 1: WebSocket -------------------------------------------------------

async def run_p1(body: str) -> list:
    """A and B each have one WebSocket. Returns one sample dict per measured message."""
    a, b = new_users()
    loop = asyncio.get_running_loop()
    ack_wait, arrive_wait = {}, {}

    ws_a = await websockets.connect(f"ws://{BASE}/ws/{a}")
    ws_b = await websockets.connect(f"ws://{BASE}/ws/{b}")

    async def read(ws, kind, waiting):
        async for raw in ws:
            msg = json.loads(raw)
            fut = waiting.get(msg.get("msgId"))
            if msg["type"] == kind and fut and not fut.done():
                fut.set_result((time.perf_counter(), len(raw.encode("utf-8"))))

    readers = [asyncio.create_task(read(ws_a, "ack", ack_wait)),
               asyncio.create_task(read(ws_b, "chat", arrive_wait))]

    samples = []
    try:
        for k in range(WARMUP + N_MESSAGES):
            msg = chat_message(a, b, body)
            raw = encode(msg)
            ack_fut, arr_fut = loop.create_future(), loop.create_future()
            ack_wait[msg["msgId"]], arrive_wait[msg["msgId"]] = ack_fut, arr_fut

            t0 = time.perf_counter()
            await ws_a.send(raw)
            t_ack, ack_len = await asyncio.wait_for(ack_fut, TIMEOUT)
            t_arr, arr_len = await asyncio.wait_for(arr_fut, TIMEOUT)

            if k >= WARMUP:
                payload = len(raw.encode("utf-8"))
                samples.append({
                    "ack_ms": (t_ack - t0) * 1000,
                    "deliver_ms": (t_arr - t0) * 1000,
                    "json_bytes": payload,
                    "send_bytes": ws_frame_header(payload, masked=True) + payload,
                    "ack_bytes": ws_frame_header(ack_len, masked=False) + ack_len,
                    "deliver_bytes": ws_frame_header(arr_len, masked=False) + arr_len,
                })
    finally:
        for task in readers:
            task.cancel()
        await ws_a.close()
        await ws_b.close()
    return samples


# --- Protocol 2: HTTP POST + SSE --------------------------------------------------

async def run_p2(body: str) -> list:
    """A sends with POST /send, B receives on GET /events (SSE). One sample per message."""
    a, b = new_users()
    loop = asyncio.get_running_loop()
    arrive_wait = {}
    stream_open = asyncio.Event()

    async with httpx.AsyncClient(base_url=f"http://{BASE}", timeout=TIMEOUT) as client:

        async def read_events():
            async with client.stream("GET", f"/events/{b}") as resp:
                lines = []
                async for line in resp.aiter_lines():
                    stream_open.set()  # first line ("retry: ...") = B is online
                    if line != "":
                        lines.append(line)
                        continue
                    # An empty line ends one SSE event.
                    data = [ln[len("data: "):] for ln in lines if ln.startswith("data: ")]
                    if data:
                        msg = json.loads(data[0])
                        event_bytes = sum(len(ln.encode("utf-8")) + 1 for ln in lines) + 1
                        fut = arrive_wait.get(msg.get("msgId"))
                        if fut and not fut.done():
                            fut.set_result((time.perf_counter(), event_bytes))
                    lines = []

        reader = asyncio.create_task(read_events())
        await asyncio.wait_for(stream_open.wait(), TIMEOUT)

        samples = []
        try:
            for k in range(WARMUP + N_MESSAGES):
                msg = chat_message(a, b, body)
                raw = encode(msg).encode("utf-8")
                arr_fut = loop.create_future()
                arrive_wait[msg["msgId"]] = arr_fut

                t0 = time.perf_counter()
                resp = await client.post(f"/send/{a}", content=raw,
                                         headers={"Content-Type": "application/json"})
                t_ack = time.perf_counter()
                if resp.status_code != 200 or resp.json().get("type") != "ack":
                    raise RuntimeError(f"P2 send failed: {resp.status_code} {resp.text}")
                t_arr, event_bytes = await asyncio.wait_for(arr_fut, TIMEOUT)

                if k >= WARMUP:
                    samples.append({
                        "ack_ms": (t_ack - t0) * 1000,
                        "deliver_ms": (t_arr - t0) * 1000,
                        "json_bytes": len(raw),
                        "send_bytes": http_request_bytes(resp.request),
                        "ack_bytes": http_response_bytes(resp),
                        "deliver_bytes": event_bytes + chunk_overhead(event_bytes),
                    })
        finally:
            reader.cancel()
    return samples


# --- Summary, files and graphs -------------------------------------------------------

def summarize(protocol: str, body_chars: int, samples: list) -> dict:
    ack = [s["ack_ms"] for s in samples]
    dlv = [s["deliver_ms"] for s in samples]
    s0 = samples[0]  # byte counts are the same for every message of one size
    total = s0["send_bytes"] + s0["ack_bytes"] + s0["deliver_bytes"]
    return {
        "protocol": protocol,
        "body_chars": body_chars,
        "messages": len(samples),
        "ack_avg_ms": round(statistics.mean(ack), 3),
        "ack_median_ms": round(statistics.median(ack), 3),
        "ack_p95_ms": round(percentile(ack, 95), 3),
        "deliver_avg_ms": round(statistics.mean(dlv), 3),
        "deliver_median_ms": round(statistics.median(dlv), 3),
        "deliver_p95_ms": round(percentile(dlv, 95), 3),
        "json_bytes": s0["json_bytes"],
        "send_bytes": s0["send_bytes"],
        "ack_bytes": s0["ack_bytes"],
        "deliver_bytes": s0["deliver_bytes"],
        "total_bytes": total,
        # How much of what goes on the wire is NOT the chat message itself
        # (the JSON travels twice: A -> server and server -> B).
        "overhead_pct": round(100 * (total - 2 * s0["json_bytes"]) / total, 1),
    }


def save(rows: list) -> None:
    with open(os.path.join(HERE, "results_protocols.csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    with open(os.path.join(HERE, "results_protocols.md"), "w") as f:
        f.write(f"Loopback, {N_MESSAGES} messages per row, sent one at a time.\n\n")
        f.write("**Latency (ms)**\n\n")
        f.write("| Protocol | Body (chars) | Ack avg | Ack p95 | Delivery avg | Delivery median | Delivery p95 |\n")
        f.write("|---|---|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['protocol']} | {r['body_chars']} | {r['ack_avg_ms']} | {r['ack_p95_ms']} | "
                    f"{r['deliver_avg_ms']} | {r['deliver_median_ms']} | {r['deliver_p95_ms']} |\n")
        f.write("\n**Bytes per message (application layer)**\n\n")
        f.write("| Protocol | Body (chars) | JSON | Send | Ack | Delivery | Total | Overhead |\n")
        f.write("|---|---|---|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['protocol']} | {r['body_chars']} | {r['json_bytes']} | {r['send_bytes']} | "
                    f"{r['ack_bytes']} | {r['deliver_bytes']} | {r['total_bytes']} | {r['overhead_pct']}% |\n")


def plot(rows: list) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")  # draw to files, no window
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib is not installed -> no graphs (pip install matplotlib)")
        return

    sizes = BODY_SIZES
    p1 = {r["body_chars"]: r for r in rows if r["protocol"].startswith("P1")}
    p2 = {r["body_chars"]: r for r in rows if r["protocol"].startswith("P2")}
    x = range(len(sizes))
    w = 0.38
    colors = ("#2a6f97", "#e07a5f")

    # Graph 1: delivery latency (A -> B) and ack latency, per protocol.
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    for ax, key, title in ((axes[0], "deliver_avg_ms", "Delivery latency A → B"),
                           (axes[1], "ack_avg_ms", "Ack latency (send → ack)")):
        ax.bar([i - w / 2 for i in x], [p1[s][key] for s in sizes], w, label="P1 WebSocket", color=colors[0])
        ax.bar([i + w / 2 for i in x], [p2[s][key] for s in sizes], w, label="P2 HTTP + SSE", color=colors[1])
        ax.set_xticks(list(x))
        ax.set_xticklabels([f"{s} chars" for s in sizes])
        ax.set_ylabel("average ms")
        ax.set_title(title)
        top = max(max(p1[s][key], p2[s][key]) for s in sizes)
        ax.set_ylim(0, top * 1.35)  # leave room above the bars for the legend
        ax.legend(loc="upper left")
    fig.tight_layout()
    fig.savefig(os.path.join(HERE, "protocols_latency.png"), dpi=150)
    plt.close(fig)

    # Graph 2: total bytes on the wire per message, per protocol.
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.bar([i - w / 2 for i in x], [p1[s]["total_bytes"] for s in sizes], w, label="P1 WebSocket", color=colors[0])
    ax.bar([i + w / 2 for i in x], [p2[s]["total_bytes"] for s in sizes], w, label="P2 HTTP + SSE", color=colors[1])
    ax.set_xticks(list(x))
    ax.set_xticklabels([f"{s} chars" for s in sizes])
    ax.set_ylabel("bytes per message (send + ack + delivery)")
    ax.set_title("Bytes on the wire per chat message")
    ax.set_ylim(0, max(p2[s]["total_bytes"] for s in sizes) * 1.2)
    ax.legend(loc="upper left")
    fig.tight_layout()
    fig.savefig(os.path.join(HERE, "protocols_bytes.png"), dpi=150)
    plt.close(fig)
    print("Saved: perf/protocols_latency.png and perf/protocols_bytes.png")


async def main_async() -> None:
    rows = []
    print(f"\nProtocol comparison: {N_MESSAGES} messages per test, one at a time (loopback)\n")
    for size in BODY_SIZES:
        body = ("x" * size)
        for name, runner in (("P1 WebSocket", run_p1), ("P2 HTTP+SSE", run_p2)):
            row = summarize(name, size, await runner(body))
            rows.append(row)
            print(f"{name:<13} {size:>5} chars | delivery avg {row['deliver_avg_ms']:>7} ms "
                  f"(p95 {row['deliver_p95_ms']:>7}) | ack avg {row['ack_avg_ms']:>7} ms | "
                  f"{row['total_bytes']:>5} bytes/msg ({row['overhead_pct']}% overhead)")
    save(rows)
    print("\nSaved: perf/results_protocols.csv and perf/results_protocols.md")
    plot(rows)
    print()


if __name__ == "__main__":
    start_server()
    asyncio.run(main_async())
