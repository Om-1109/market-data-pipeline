# market-data-pipeline

A C++20 market-data pipeline inspired by electronic-trading infrastructure. It
receives exchange-style binary messages over UDP, decodes them, maintains a
limit order book, recovers from packet loss, replays recorded data and
measures latency.

It is **not** a trading bot: it produces the market view that strategies would
consume.

> **Status:** Stage 0 (project setup). No market-data code yet. See
> [PROJECT_STATE.md](PROJECT_STATE.md) for progress.

## Prerequisites

Linux or WSL2 with:

| Tool | Tested with | Purpose |
|---|---|---|
| GCC (`g++`) | 13.3 | compiler |
| Clang (`clang++`) | 18.1 | second compiler, sanitizers, fuzzing |
| `libclang-rt-<N>-dev` | matching Clang | Clang's sanitizer runtimes (separate package on Ubuntu) |
| CMake | 3.28 (needs ≥ 3.25) | build configuration |
| Ninja | 1.11 | build tool CMake drives |
| clang-format, clang-tidy | 18.1 | formatting, static analysis |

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
| `tools/` | executables: generator, UDP sender, feed handler, replay, converter |
| `tests/` | unit, integration, property, differential and fuzz tests |
| `bench/` | micro-benchmarks and the end-to-end latency harness |
| `scripts/` | helper scripts (environment report, benchmark runs) |
| `cmake/` | warning, sanitizer and dependency settings |
| `docs/` | architecture, protocol, decisions, bug log, benchmark results |
| `data/samples/` | small sample replay files (large data is git-ignored) |

## Documentation

- [Architecture](docs/architecture.md)
- [Protocol](docs/protocol.md)
- [Design decisions](docs/decisions.md)
- [Bug log](docs/bugs.md)
- [Benchmark results](docs/benchmark-results.md)
