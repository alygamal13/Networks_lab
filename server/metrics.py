"""
metrics.py - Live server metrics + dashboard page.
Owner: Habiba (task H4).

Plan, task H4: "Server metrics dashboard: active connections, messages/sec,
bytes/sec, totals."

What it counts (chat messages only, on BOTH protocols):
    received   - every chat message that passed the format check
                 (main.route_message calls record_received)
    duplicates - resends the database rejected (same msgId), so not delivered again
    delivered  - every copy actually pushed to a receiver (a group message
                 to 3 members = 3 deliveries)
    bytes      - size of each message as JSON text (protocol.encoded_size),
                 counted IN (from senders) and OUT (to receivers).
                 Acks, HTTP headers and TCP/IP headers are NOT counted.

Rates (messages/sec, bytes/sec) = what happened in the LAST 10 SECONDS,
divided by 10. A short window shows "right now", not the average since start.

Endpoints:
    GET /metrics     -> the numbers as JSON
    GET /dashboard   -> a page that shows them and refreshes every second
                        (open http://<laptop-IP>:8000/dashboard)
"""

import time
from collections import deque
from typing import Deque, Dict, Tuple

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

import protocol

WINDOW_SECONDS = 10  # rates are measured over this many recent seconds


class Metrics:
    """Counters for the server. One object is shared by the whole server.

    No locks needed: the server runs on ONE asyncio thread, so two
    connections never change these numbers at the same instant.
    """

    def __init__(self) -> None:
        self.started = time.time()          # when the server started
        self.received = 0
        self.duplicates = 0
        self.delivered = 0
        self.bytes_in = 0
        self.bytes_out = 0
        # Recent events: (time, "in" or "out", bytes). Old ones are dropped,
        # so this never grows bigger than about 10 seconds of traffic.
        self._recent: Deque[Tuple[float, str, int]] = deque()

    # ---- called by main.route_message ------------------------------------
    def record_received(self, msg: Dict) -> None:
        size = protocol.encoded_size(msg)
        self.received += 1
        self.bytes_in += size
        self._recent.append((time.monotonic(), "in", size))

    def record_duplicate(self) -> None:
        self.duplicates += 1

    def record_delivered(self, msg: Dict) -> None:
        size = protocol.encoded_size(msg)
        self.delivered += 1
        self.bytes_out += size
        self._recent.append((time.monotonic(), "out", size))

    # ---- read by /metrics -------------------------------------------------
    def _drop_old(self) -> None:
        limit = time.monotonic() - WINDOW_SECONDS
        while self._recent and self._recent[0][0] < limit:
            self._recent.popleft()

    def snapshot(self, active_connections: int) -> Dict:
        """All numbers at this moment, ready to send as JSON."""
        self._drop_old()
        msgs_in = sum(1 for _, kind, _ in self._recent if kind == "in")
        msgs_out = sum(1 for _, kind, _ in self._recent if kind == "out")
        bytes_in = sum(b for _, kind, b in self._recent if kind == "in")
        bytes_out = sum(b for _, kind, b in self._recent if kind == "out")
        return {
            "activeConnections": active_connections,
            "uptimeSeconds": round(time.time() - self.started),
            "windowSeconds": WINDOW_SECONDS,
            "messagesInPerSec": round(msgs_in / WINDOW_SECONDS, 2),
            "messagesOutPerSec": round(msgs_out / WINDOW_SECONDS, 2),
            "bytesInPerSec": round(bytes_in / WINDOW_SECONDS, 1),
            "bytesOutPerSec": round(bytes_out / WINDOW_SECONDS, 1),
            "totals": {
                "received": self.received,
                "delivered": self.delivered,
                "duplicates": self.duplicates,
                "bytesIn": self.bytes_in,
                "bytesOut": self.bytes_out,
            },
        }


def make_router(manager, metrics: Metrics) -> APIRouter:
    """`manager` = Aly's ConnectionManager: its count() is the number of
    phones connected right now (WebSocket + SSE)."""
    router = APIRouter()

    @router.get("/metrics")
    async def get_metrics():
        return metrics.snapshot(manager.count())

    @router.get("/dashboard", response_class=HTMLResponse)
    async def dashboard():
        return DASHBOARD_HTML

    return router


# The dashboard page. It asks GET /metrics every second and fills in the
# boxes. Plain HTML + a few lines of JavaScript, no libraries.
DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Server metrics</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 0; padding: 24px;
         background: #f4f5f7; color: #1d2330; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  p.sub { margin: 0 0 20px; color: #5b6475; font-size: 14px; }
  .grid { display: grid; gap: 12px;
          grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); }
  .box { background: #fff; border-radius: 10px; padding: 14px 16px;
         box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  .label { font-size: 13px; color: #5b6475; }
  .value { font-size: 28px; font-weight: 600; margin-top: 4px;
           font-variant-numeric: tabular-nums; }
  h2 { font-size: 15px; margin: 24px 0 10px; }
  #status { font-size: 13px; margin-top: 20px; color: #5b6475; }
  #status.bad { color: #b42318; }
</style>
</head>
<body>
<h1>Server metrics</h1>
<p class="sub">Chat messages on both protocols. Rates = average over the last 10 seconds.</p>

<div class="grid">
  <div class="box"><div class="label">Active connections</div><div class="value" id="conn">-</div></div>
  <div class="box"><div class="label">Messages in / sec</div><div class="value" id="min">-</div></div>
  <div class="box"><div class="label">Messages out / sec</div><div class="value" id="mout">-</div></div>
  <div class="box"><div class="label">Bytes in / sec</div><div class="value" id="bin">-</div></div>
  <div class="box"><div class="label">Bytes out / sec</div><div class="value" id="bout">-</div></div>
</div>

<h2>Totals since the server started</h2>
<div class="grid">
  <div class="box"><div class="label">Messages received</div><div class="value" id="trec">-</div></div>
  <div class="box"><div class="label">Messages delivered</div><div class="value" id="tdel">-</div></div>
  <div class="box"><div class="label">Duplicates blocked</div><div class="value" id="tdup">-</div></div>
  <div class="box"><div class="label">Bytes in</div><div class="value" id="tbin">-</div></div>
  <div class="box"><div class="label">Bytes out</div><div class="value" id="tbout">-</div></div>
  <div class="box"><div class="label">Uptime</div><div class="value" id="up">-</div></div>
</div>

<div id="status">Connecting...</div>

<script>
function set(id, value) { document.getElementById(id).textContent = value; }

function uptime(s) {
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), sec = s % 60;
  return (h ? h + "h " : "") + (h || m ? m + "m " : "") + sec + "s";
}

async function refresh() {
  const status = document.getElementById("status");
  try {
    const r = await fetch("/metrics", { cache: "no-store" });
    const m = await r.json();
    set("conn", m.activeConnections);
    set("min", m.messagesInPerSec);
    set("mout", m.messagesOutPerSec);
    set("bin", m.bytesInPerSec);
    set("bout", m.bytesOutPerSec);
    set("trec", m.totals.received);
    set("tdel", m.totals.delivered);
    set("tdup", m.totals.duplicates);
    set("tbin", m.totals.bytesIn);
    set("tbout", m.totals.bytesOut);
    set("up", uptime(m.uptimeSeconds));
    status.textContent = "Updated " + new Date().toLocaleTimeString();
    status.className = "";
  } catch (e) {
    status.textContent = "Server not reachable - retrying...";
    status.className = "bad";
  }
}

refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>
"""
