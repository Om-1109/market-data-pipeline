# Project state

Paste this file into a new chat to continue. It is the source of truth, not
chat memory.

**Project:** a C++20 order book pipeline on real data from Delta Exchange India.
It replaces the old design (synthetic binary messages over UDP), which is saved
in the tag `archive/stage-0`. See ADR-008 in `docs/decisions.md`.

## Rules (short form)

1. One step at a time; stop after each step and wait for Om's approval. Show a
   plan and get approval before writing code.
2. After each step, report: what changed, the exact verify command, and the 2-3
   C++ ideas Om must understand.
3. Small readable C++20; comments explain WHY; explain every advanced feature when it first appears.
4. Compile and test everything; show real output; untested code is marked UNTESTED.
5. Correctness before optimisation: bottleneck → hypothesis → benchmark → change → re-benchmark → record.
6. Record significant design choices in docs/decisions.md (context, decision, alternatives, consequences).
7. Be honest: say when Om is wrong, when code is buggy (with root cause), when an optimisation is unneeded.
8. Dependencies: standard library, GoogleTest, Google Benchmark, HdrHistogram and simdjson for C++;
   `websockets` for Python. All pinned. No Boost without approval.
9. Docs as we go: README, architecture, decisions, bugs, protocol, benchmark-results.
10. Make Om think. Quizzes and exercises only when Om asks for them.
11. Prices and quantities are integers, never floating point.
12. Never invent specs, test results, benchmark numbers or exchange behaviour; verify first.
    If real data disagrees with the design, stop and show the raw message.
13. Om writes `parse_decimal()` by hand. Claude declares it, writes its failing tests and a stub
    that returns an error, then reviews Om's version.
14. Every benchmark result states machine, power mode, flags, background load, number of runs.
15. No number goes on the resume without its measurement conditions.
16. Om does every commit, push and merge; Claude never does. One branch per step.
17. Never delete files or history without asking Om.
18. Plain Claude Code only: file editing, bash, git and gh. No MCP servers, plugins, skills or subagents.
19. No code "for later". A folder exists only once it has a real file in it.

**Exceptions for the current run only** (Steps 2 and 3 plus hardening; they end with its
final report): Claude makes small local commits on `feat/recorder`, `feat/parser` and
`feat/validation`, and may use at most one helper agent at a time. Never push, never
merge into `main`. Real exchange data never goes into git.

## Phase 1

| Step | Branch | Content | Status |
|---|---|---|---|
| 1 | `chore/foundation` | foundation, CI, docs for the new design | done, merged (PR #1) |
| 2 | `feat/recorder` | `scripts/record.py`, `scripts/verify_capture.py` | committed locally, waiting for Om's review |
| 3 | `feat/parser` | message types, parser, checksum, `tools/parse_capture` | draft outside the repo |
| hardening | `feat/validation` | reference book, fault injection, property tests, data report | not started |

**Out of scope for Phase 1:** order book, applying diffs, threads, ring buffer,
binary log, new benchmarks, fuzz targets, C++ WebSocket client, stats.

**Phase 1 is done when:**

- CI is green on GCC and Clang, with ASan/UBSan.
- `parse_capture` processes 24 hours of Om's recorded data with zero parse errors.
- Every test required for the parser exists and passes.
- `docs/decisions.md` says why this feed (done, ADR-008), why integer prices, why
  simdjson, and why the raw capture is stored unmodified.

**Agreed for later steps**

- Step 3: write the types and the `parse_decimal()` tests first, then stop for Om to implement it.
- Step 3: the parser is a small class, because it holds the decimals per symbol and a reused buffer.
- Step 3: `parse_capture` lives in `tools/parse_capture/`.

## Done

- CMake build (C++20, strict warnings as errors on our targets only), 8 presets
  (gcc/clang × debug, release, asan-ubsan, tsan), FetchContent deps pinned by commit.
- `mdp::bench::build_info()` library, `mdp_build_info` tool, 3 GoogleTest tests,
  1 scaffold Google Benchmark, `scripts/env_report.sh`.
- All 8 presets build and pass their tests on Om's laptop.
- UBSan fails the test run, not just prints: checked with a deliberate signed
  overflow under gcc-asan-ubsan and clang-asan-ubsan.
- clang-format and clang-tidy clean (version 21). CI green on `main`.
- Recorder and capture checker, tested against a fake exchange, and a CI job for them.
  A 20-minute live recording has no gaps and correct snapshot checksums.

## Broken or unverified

- The new CI job `recorder tests` has not run on GitHub yet. CI runs on pull requests
  and on pushes to `main`, not on other pushes.
- Recorder: how it behaves when the laptop really sleeps is UNTESTED; the tests only
  freeze the program. How Delta answers a request with one bad and one good symbol after
  a reconnect is not known; both a partial and a complete rejection are handled.
- Do not combine `nohup` with `timeout` on the laptop: after the terminal closes, its
  `timeout` (uutils 0.10.0) no longer ends the recording.
- `verify_capture.py` fails if a symbol from an earlier run is missing in a later one. Use
  another folder (`--out`) to record other symbols.
- The perf part of `scripts/env_report.sh` is UNTESTED against real perf output.
- Feed: the checksum of an *update* is not confirmed yet; it needs an order book
  (`docs/protocol.md`).

## Next three tasks

1. Om: review `feat/recorder`.
2. Check the 2-hour recording (started 2026-12-29 04:18 UTC, log in `data/logs/`).
3. Step 3 on `feat/parser`: continue from the draft in `~/.cache/mdp-recovered/part-b`
   (types, parser, checksum, `parse_capture`, tests). Still missing: the synthetic sample,
   ADR-010 (integer prices), ADR-011 (simdjson), all 8 presets. The draft of
   `parse_capture` skips every line that starts with `#`; it must report `#ESCAPED` lines.

## Time log

Real hours per step.

| Step | Actual |
|---|---|
| 1 | done, hours not recorded |

## Environment

**Om's laptop (main machine; all reported benchmark numbers come from here)**
- Windows + WSL2, Ubuntu 26.04.1 LTS, kernel 6.6.87.2-microsoft-standard-WSL2
- Intel Core i5-13420H: 4 P-cores (2 threads each, up to 4.6 GHz) + 4 E-cores
  (up to 3.4 GHz) = 12 threads. WSL2 shows a virtual 6 cores × 2 threads.
- About 10.7 GiB RAM visible to WSL2
- GCC 15.2.0, Clang 21.1.8, CMake 4.2.3, Ninja 1.13.2, clang-format/tidy 21.1.8, gdb 17.1, git 2.53.0
- Python 3.14.4, uv
- perf: not installed. Hardware counters in WSL2 probably unavailable (to verify).
- Benchmarks plugged in, Windows best-performance power mode.
- Measurement limits: Windows schedules WSL2 vCPUs onto P- or E-cores (Linux
  pinning does not pin physical cores); CPU frequency controlled by Windows;
  thermal throttling on long runs. Trust A-vs-B comparisons, label absolute numbers "WSL2 laptop".

**Claude's cloud container (builds and tests only; its timings are never reported)**
- Ubuntu 24.04.5, 4 vCPU Xeon (KVM), 15 GiB, GCC 13.3, Clang 18.1.3 (+ libclang-rt-18-dev), CMake 3.28.3, Ninja 1.11.1, no perf.

**Om's C++ starting point (Stage 0):** 0/3 on classes/RAII, pointers/references,
templates, move semantics, threads, atomics; 1/3 on STL. Git: comfortable with
commit/branch/push/pull, not yet with merge conflicts. Has used Claude Code.
