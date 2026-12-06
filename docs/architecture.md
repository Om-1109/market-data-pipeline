# Architecture

> Filled in stage by stage. Stage 0: module layout and dependency rule only.

## Data flow (target)

```text
generator ──► replay file ──► udp_sender ══ line A ══╗
                                         ══ line B ══╬══► feed handler ──► decoder ──► order book
                                                     ║    (arbitration,
                              retransmission/snapshot╝     gap recovery)
```

## Modules and the dependency rule

Each module is its own CMake library. A module may only use what it links to.

| Module | Responsibility | May depend on |
|---|---|---|
| `protocol` | wire format: message layouts, constants, byte order | — |
| `decoder` | bytes → typed messages, bounds-checked | protocol |
| `book` | limit order book (reference and optimised) | protocol |
| `feed` | UDP I/O, A/B arbitration, gap detection, recovery | protocol, decoder |
| `replay` | replay-file reading/writing, pacing | protocol, decoder, book |
| `concurrency` | queues between threads | — |
| `memory` | pools, arenas, allocation counting | — |
| `benchmark` | build info, timing, latency histograms | — |

Key rule: `book` does not know about the network. It receives decoded messages
from whoever calls it (feed handler, replay engine or tests), which is what
makes it testable in isolation.
