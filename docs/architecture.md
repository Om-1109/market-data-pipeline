# Architecture

> Phase 1 only: foundation, recorder, message types and parser. Parts marked
> with a later step do not exist yet.

## Data flow

```text
Delta Exchange India          scripts/record.py         data/               tools/parse_capture
ob_updates (WebSocket)  ──►                       ──►   raw capture   ──►   (Step 3)
                                                        files               uses the C++ parser
```

`scripts/capture.py` defines the format of the raw capture files.

Recording and parsing are separate programs. The recorder saves each message
unmodified, so a parser bug can be fixed and the same data parsed again.

## Modules and the dependency rule

Each C++ module is its own CMake library and links only the modules it may use.

| Module | Responsibility | May depend on | Status |
|---|---|---|---|
| `benchmark` | build info for benchmark results | — | exists |
| `parser` | message types, JSON to typed messages, checksum | — | Step 3 |

Key rule: the parser does not know where its bytes come from. It receives one
message as text, so tests, recorded files and any other source use the same code.

The build does not enforce the table above, so check it in review (see ADR-008). All
modules share `include/`, so a forbidden `#include` compiles. A forbidden call also
builds if the final program links the other module, as the shared test program does.

## Programs

| Program | Purpose | Status |
|---|---|---|
| `tools/build_info` | prints compiler and build settings | exists |
| `scripts/env_report.sh` | prints machine and toolchain details | exists |
| `scripts/record.py` | records the live feed to files | exists |
| `scripts/verify_capture.py` | checks a capture: messages, gaps, disconnects, checksums, formats | exists |
| `tools/parse_capture` | parses a capture, counts messages and errors | Step 3 |
