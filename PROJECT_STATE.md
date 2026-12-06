# Project state

Paste this file into a new chat to continue. It is the source of truth, not
chat memory.

## Rules (short form)

1. One stage at a time; stop after each stage and wait for Om's approval.
2. Teach before implementing: what, why it exists in trading, where it fits, concepts, example, design.
3. Small readable C++20; comments explain WHY; explain every advanced feature when it first appears.
4. Compile and test everything; show real output; untested code is marked UNTESTED.
5. Correctness before optimisation: bottleneck → hypothesis → benchmark → change → re-benchmark → record.
6. Record significant design choices in docs/decisions.md (context, decision, alternatives, consequences).
7. Be honest: say when Om is wrong, when code is buggy (with root cause), when an optimisation is unneeded.
8. Dependencies: standard library, GoogleTest, Google Benchmark, HdrHistogram only. No Boost without approval.
9. Docs as we go: README, architecture, decisions, bugs, protocol, benchmark-results.
10. Make Om think: predictions, exercises, quizzes; withhold quiz answers until Om has tried.
11. Prices and quantities are integers, never floating point.
12. Never invent specs, test results, benchmark numbers or exchange behaviour; verify first.
13. Om writes first, Claude reviews strictly: Stage 2 (reference book), Stage 6 (gap recovery), Stage 9 mutex queue.
14. Every benchmark result states machine, power mode, flags, background load, number of runs.
15. No number goes on the resume without its measurement conditions.
16. One commit per finished stage, message written by Om after a suggested subject; tag stage-N.
17. Effort hint at each stage start: high for Stages 2, 6, 8, 9 and hard bugs; medium otherwise.
18. Over budget by >25% → propose cuts in order: Stage 11 real data (one day, one instrument),
    then ITCH, then Stage 10 down to two optimisations, then extra fuzzing.
    Never cut: reference book, differential testing, gap-recovery tests, SPSC stress test + TSan.
19. Stage end format: built / fit / files / commands / test results / decisions / learning
    checklist / 3 quiz questions / 1 deliberate-failure exercise / next-stage preview
    (+5 interview questions after stages 2, 4, 6, 8, 10, 12).

## Current stage

**Stage 0: environment and setup. In progress.**

## Done

- Repo structure, CMake build (C++20, strict warnings as errors), 8 presets
  (gcc/clang × debug, release, asan-ubsan, tsan), FetchContent deps pinned by commit.
- Minimal code: `mdp::bench::build_info()` library, `mdp_build_info` tool,
  3 GoogleTest tests, 1 scaffold Google Benchmark.
- In the cloud container: all 8 presets build with 0 warnings, all tests pass;
  ASan, UBSan and TSan each proven to catch a deliberate bug with both compilers.
- clang-format and clang-tidy clean (clang 18).
- CI workflow written (`.github/workflows/ci.yml`), `scripts/env_report.sh`, docs outlines, ADR-001..007.

## Broken or unverified

- CI: first run pending (see commit `Stage 0: build system...`).
- Nothing yet verified on Om's laptop (GCC 15.2, Clang 21.1, CMake 4.2).
- perf part of `scripts/env_report.sh` is UNTESTED against real perf output.

## Next three tasks

1. Check the first CI run; fix any failing job (show the real error first).
2. Om: clone in WSL2, build + test all 8 presets, run benchmark, env_report.sh, perf check.
3. Stage 0 quiz + deliberate-failure exercise, tag stage-0; then C++ foundations block 1 (4h).

## Time log (budget: 92h incl. 8h C++ foundations)

Log real hours per stage. Om's instruction: no budget warnings or cut proposals until after Stage 2.

| Stage | Budget | Actual |
|---|---|---|
| 0 | 3h | in progress |

## Environment

**Om's laptop (main machine; all reported benchmark numbers come from here)**
- Windows + WSL2, Ubuntu 26.04.1 LTS, kernel 6.6.87.2-microsoft-standard-WSL2
- Intel Core i5-13420H: 4 P-cores (2 threads each, up to 4.6 GHz) + 4 E-cores
  (up to 3.4 GHz) = 12 threads. WSL2 shows a virtual 6 cores × 2 threads.
- 7.6 GiB RAM visible to WSL2
- GCC 15.2.0, Clang 21.1.8, CMake 4.2.3, Ninja 1.13.2, clang-format/tidy 21.1.8, gdb 17.1, git 2.53.0
- perf: not installed yet. Hardware counters in WSL2 probably unavailable (to verify).
- Benchmarks plugged in, Windows best-performance power mode.
- Measurement limits: Windows schedules WSL2 vCPUs onto P- or E-cores (Linux
  pinning does not pin physical cores); CPU frequency controlled by Windows;
  thermal throttling on long runs. Trust A-vs-B comparisons, label absolute numbers "WSL2 laptop".

**Claude's cloud container (builds and tests only; its timings are never reported)**
- Ubuntu 24.04.5, 4 vCPU Xeon (KVM), 15 GiB, GCC 13.3, Clang 18.1.3 (+ libclang-rt-18-dev), CMake 3.28.3, Ninja 1.11.1, no perf.

**Om's C++ starting point (Stage 0):** 0/3 on classes/RAII, pointers/references,
templates, move semantics, threads, atomics; 1/3 on STL. Git: comfortable with
commit/branch/push/pull, not yet with merge conflicts. Has used Claude Code.
