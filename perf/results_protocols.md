Loopback, 100 messages per row, sent one at a time.

**Latency (ms)**

| Protocol | Body (chars) | Ack avg | Ack p95 | Delivery avg | Delivery median | Delivery p95 |
|---|---|---|---|---|---|---|
| P1 WebSocket | 20 | 0.963 | 1.896 | 0.908 | 0.725 | 1.824 |
| P2 HTTP+SSE | 20 | 1.845 | 2.831 | 1.938 | 1.744 | 2.943 |
| P1 WebSocket | 1000 | 0.858 | 1.387 | 0.813 | 0.73 | 1.22 |
| P2 HTTP+SSE | 1000 | 1.554 | 1.797 | 1.636 | 1.583 | 1.883 |

**Bytes per message (application layer)**

| Protocol | Body (chars) | JSON | Send | Ack | Delivery | Total | Overhead |
|---|---|---|---|---|---|---|---|
| P1 WebSocket | 20 | 171 | 179 | 152 | 175 | 506 | 32.4% |
| P2 HTTP+SSE | 20 | 171 | 382 | 274 | 226 | 882 | 61.2% |
| P1 WebSocket | 1000 | 1151 | 1159 | 152 | 1155 | 2466 | 6.7% |
| P2 HTTP+SSE | 1000 | 1151 | 1363 | 274 | 1207 | 2844 | 19.1% |
