# market-data-pipeline

A C++20 order book pipeline fed by real market data: the public `ob_updates`
WebSocket channel of Delta Exchange India (BTCUSD and ETHUSD, no API key).

Phase 1 covers the first part of the pipeline:

1. **Foundation:** build system, sanitizers, CI, docs.
2. **Recorder:** a Python script that saves every message exactly as received.
3. **Parser:** C++ code that turns recorded messages into typed structs, with
   integer prices and no floating point.

Building the order book itself is not part of Phase 1. This is **not** a trading
bot: it only reads public data.

> **Status:** Phase 1, Step 1 (foundation). No market-data code yet. See
> [PROJECT_STATE.md](PROJECT_STATE.md) for progress.

## Prerequisites

Linux or WSL2 with:

| Tool | Tested with | Purpose |
|---|---|---|
| GCC (`g++`) | 13.3, 15.2 | compiler |
| Clang (`clang++`) | 18.1, 21.1 | second compiler, sanitizers |
| `libclang-rt-<N>-dev` | matching Clang | Clang's sanitizer runtimes (separate package on Ubuntu) |
| CMake | 3.28, 4.2 (needs ≥ 3.25) | build configuration |
| Ninja | 1.11, 1.13 | build tool CMake drives |
| clang-format, clang-tidy | 18.1, 21.1 | formatting, static analysis |

"Tested with" lists only versions on which every preset has actually been
built and tested. Newer versions are expected to work; they are added once verified.

On Ubuntu:

```bash
sudo apt install -y build-essential cmake ninja-build clang clang-format clang-tidy gdb
```

```bash
sudo apt install -y libclang-rt-$(clang --version | grep -oP 'version \K[0-9]+')-dev
```

First configure downloads GoogleTest and Google Benchmark (pinned commits), so it
needs network access.

On WSL2, clone into the Linux filesystem (for example `~/market-data-pipeline`),
not under `/mnt/c`: cross-OS file access is much slower.

## Build and test

Every configuration is a CMake preset named `<compiler>-<config>`:

| Config | What it is for |
|---|---|
| `debug` | development: no optimisation, assertions on |
| `release` | benchmarks: `-O3`, assertions off |
| `asan-ubsan` | memory errors and undefined behaviour |
| `tsan` | data races |

Compilers: `gcc` or `clang`. For example:

```bash
cmake --preset gcc-debug
```

```bash
cmake --build --preset gcc-debug
```

```bash
ctest --preset gcc-debug
```

Build output goes to `build/<preset>/`. List all presets with `cmake --list-presets`.

Build and test all 8 presets. It stops at the first failure, names the preset
and exits non-zero:

```bash
( for p in {gcc,clang}-{debug,release,asan-ubsan,tsan}; do
    cmake --preset "$p" && cmake --build --preset "$p" && ctest --preset "$p" ||
      { echo "FAILED: $p"; exit 1; }
  done
  echo "ALL 8 PRESETS PASSED" )
```

The same formatting and static-analysis checks as CI (needs the `clang-debug` build).
`-co --exclude-standard` includes new files that are not yet added to git:

```bash
git ls-files -co --exclude-standard '*.cpp' '*.hpp' | xargs clang-format --dry-run --Werror &&
  git ls-files -co --exclude-standard '*.cpp' | xargs clang-tidy -p build/clang-debug --quiet
```

Other useful commands:

```bash
./build/gcc-release/bench/mdp_microbench
```

```bash
scripts/env_report.sh build/gcc-release
```

## Repository layout

| Path | Contents |
|---|---|
| `include/mdp/<module>/` | public headers, included as `"mdp/<module>/x.hpp"` |
| `src/<module>/` | implementation files; one CMake library per module |
| `tools/` | executables (now: `mdp_build_info`, which prints build settings) |
| `tests/` | unit tests |
| `bench/` | micro-benchmarks (now: a scaffold that proves Google Benchmark works) |
| `scripts/` | helper scripts (now: the environment report) |
| `cmake/` | warning, sanitizer and dependency settings |
| `docs/` | architecture, feed protocol, decisions, bug log, benchmark results |

A folder exists only once it has a real file in it. Recorded data goes to `data/`,
which is git-ignored except for `data/samples/`.

## Documentation

- [Architecture](docs/architecture.md)
- [Feed protocol](docs/protocol.md)
- [Design decisions](docs/decisions.md)
- [Bug log](docs/bugs.md)
- [Benchmark results](docs/benchmark-results.md)
