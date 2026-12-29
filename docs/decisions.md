# Design decisions

Each record: context, decision, alternatives considered, consequences.
Records are never deleted; a reversed decision gets a new record that
supersedes the old one.

ADR-001 to ADR-007 were written for the first design (synthetic binary messages
over UDP, saved in the tag `archive/stage-0`). ADR-008 replaced that design.
Records without a status line are still in force.

## ADR-001: CMake presets, one per compiler and configuration (Stage 0)

- **Context:** The project must build in four configurations (debug, release,
  ASan+UBSan, TSan) with two compilers, identically on a laptop, a cloud
  container and CI.
- **Decision:** CMake with the Ninja generator. `CMakePresets.json` defines 8
  presets named `<compiler>-<config>`, each building into `build/<preset>/`.
- **Alternatives:** (a) 4 presets plus a `CXX` environment variable to choose
  the compiler: fewer lines, but both compilers would share one build directory
  and the compiler choice would be invisible in commands. (b) Make, or
  hand-written scripts: no standard way to describe configurations.
- **Consequences:** The presets file is long but every build is a single,
  explicit command. GCC and Clang builds sit side by side for comparisons.

## ADR-002: Dependencies via FetchContent, pinned by commit hash (Stage 0)

- **Context:** Only GoogleTest and Google Benchmark are needed now. Builds must
  be reproducible on every machine.
- **Decision:** CMake `FetchContent` downloads them at configure time, pinned to
  the commit of a release (GoogleTest v1.18.0, Benchmark v1.10.0).
- **Alternatives:** (a) Ubuntu packages: versions differ between my container
  (24.04) and the laptop (26.04). (b) Copying sources into the repo: bloats it
  and hides upgrades. (c) Pinning by tag: upstream can move a tag.
  (d) Release tarballs with a SHA-256: equally reproducible, but tarball
  downloads are blocked in the cloud development container while git is not.
- **Consequences:** First configure needs network. Upgrading means changing one
  hash on purpose.

## ADR-003: Strict warnings per target, as errors (Stage 0)

- **Context:** Silent conversions (e.g. a 64-bit price narrowed to 32 bits,
  a signed quantity turned unsigned) are exactly the bugs that corrupt books.
- **Decision:** `-Wall -Wextra -Wpedantic -Wconversion -Wsign-conversion
  -Wshadow` and others, with `-Werror`, applied per target with
  `mdp_set_warnings()`. `-Wsign-conversion` is explicit because GCC's
  `-Wconversion` does not include it in C++ while Clang's does.
- **Alternatives:** Global `add_compile_options`: would also apply to
  GoogleTest/Benchmark sources, which do not compile warning-free under these
  flags on every compiler version.
- **Consequences:** A new compiler version can add warnings and break our build;
  that is intended (we look at them). `-DMDP_WARNINGS_AS_ERRORS=OFF` exists for
  emergencies only.

## ADR-004: Sanitizers as global flags on Debug builds (Stage 0)

- **Context:** Sanitizers only find bugs in instrumented code; TSan reports
  false races if some code is not instrumented. ASan and TSan cannot be combined.
- **Decision:** `MDP_SANITIZER` adds `-fsanitize=...` to all code including
  dependencies. Separate presets for ASan+UBSan and TSan. Both use Debug builds
  (assertions on, exact stack traces). UBSan uses `-fno-sanitize-recover=all` so
  undefined behaviour fails the test instead of printing a warning.
- **Alternatives:** Sanitizers on optimised builds (`-O1`/`-O2`): faster and
  closer to production code; worth adding if test suites get slow.
- **Consequences:** Verified in Stage 0: each sanitizer catches a deliberate
  bug (heap overflow, signed overflow, data race) with both compilers, and that
  bug passes silently in the other configurations.

## ADR-005: Directory layout, `mdp/` include prefix, one library per module (Stage 0)

> **Status: partly superseded by ADR-008.** No longer valid: the UDP sender and
> `tools/feed_handler/`, and the claim that a forbidden dependency is always a
> build error. Still valid: the `include/mdp/<module>/` layout, one library per
> module, and the `mdp::bench` namespace.

- **Context:** Initial layout given in the project brief.
- **Decision:** Kept, with four changes: headers under `include/mdp/<module>/`;
  a `cmake/` folder; `tools/feed_handler/` (the brief had a sender but no
  receiver); `scripts/`. Each module is a CMake library, and dependencies follow
  the table in `docs/architecture.md`. The C++ namespace for the benchmark
  module is `mdp::bench`, because `mdp::benchmark` would hide Google
  Benchmark's `::benchmark` inside namespace `mdp`.
- **Alternatives:** One big library: simpler, but nothing stops the order book
  from quietly depending on network code.
- **Consequences:** A forbidden dependency becomes a build error.

## ADR-006: CI on GitHub Actions, ubuntu-26.04, actions pinned by hash (Stage 0)

- **Context:** The laptop runs Ubuntu 26.04 with GCC 15 / Clang 21; the cloud
  container runs Ubuntu 24.04 with GCC 13 / Clang 18.
- **Decision:** CI runs all 8 presets plus a format/clang-tidy job on the
  `ubuntu-26.04` image (pinned, not `ubuntu-latest`). Third-party actions are
  pinned to a commit hash.
- **Alternatives:** `ubuntu-latest`: the image can change without warning.
- **Consequences:** Three toolchains (container, laptop, CI) catch
  compiler-specific problems early. The clang-format in CI is the reference
  if versions format code differently.

## ADR-007: 8 extra hours of C++ foundations (Stage 0)

> **Status: superseded by ADR-008.** The stages and the hour budget it refers to
> belonged to the UDP design.

- **Context:** Self-rated 0/3 on classes, pointers/references, templates, move
  semantics, threads and atomics. Stages 1, 2 and 9 depend on them.
- **Decision:** Three just-in-time study blocks (4h before Stage 1, 2h before
  Stage 2, 2h before Stage 9), based on learncpp.com where it fits, with
  exercises kept outside this repo. Total budget 84h → 92h.
- **Alternatives:** Learn while building: turns stages into copy-paste.
- **Consequences:** About 10% over the original budget before any overrun.

## ADR-008: Real Delta Exchange India feed instead of synthetic UDP messages (Phase 1, Step 1)

- **Context:** The first design generated its own binary messages and sent them
  over UDP. Data we invent only contains the problems we thought of.
- **Decision:** Use the public `ob_updates` WebSocket channel of Delta Exchange
  India for BTCUSD and ETHUSD. It is free, needs no API key and works from India.
  It sends a full snapshot, then the net changes, published every 100 ms, with a
  sequence number to detect lost messages and a CRC32 checksum to verify the
  resulting book. This supersedes the UDP design, the tools listed in ADR-005, and
  ADR-007.
- **Alternatives:** (a) Keep the synthetic UDP feed: full control and closer to
  how exchanges distribute data internally, but nothing outside the project can
  prove our output right. (b) Recorded exchange files such as Nasdaq ITCH: real
  and binary, but historical, so there are no live disconnects to handle.
- **Consequences:** Messages are JSON text over TCP, so UDP packet loss and A/B
  line arbitration are out of the project. We depend on a service we do not
  control: its format can change and it can go down. `docs/protocol.md` therefore
  separates what we have seen on the live feed from what is only documented.
  A capture is not a tick-by-tick history: a level added and removed within one
  100 ms interval never appears, although `seq` has no gap.
- **Correction to ADR-005:** the build does not catch a forbidden dependency. All
  modules share `include/`, so the include compiles. Modules are static libraries,
  which are not linked on their own, so a forbidden call also builds when the final
  program links the other module; `mdp_unit_tests` links them all. We check
  dependencies in review. One test program per module would catch forbidden calls,
  but is not worth it for a single module.

## ADR-009: The raw capture stores every message unmodified (Phase 1, Step 2)

- **Context:** A live market cannot be recorded a second time. Our understanding of
  the feed, and our parser, will contain mistakes at first.
- **Decision:** The recorder writes the exact bytes of each message, before it tries
  to understand them, one message per line after the local receive time. It adds
  only marker lines, for connects, disconnects and sequence gaps. Everything else
  (typed messages, statistics, an order book) is computed later from these files.
- **Alternatives:** (a) Parse first and store typed records: smaller files, but a
  parser bug would destroy data for good. (b) Decode the JSON and write it again:
  this can change number formats and field order, and the checksum depends on the
  exact price text. (c) Capture network packets: complete, but encrypted.
- **Consequences:** Any later step can be repeated on the same data. Files are bigger
  than typed records (gzip helps a lot), and every reader has to parse JSON. There
  is one exception: a message that contains a line break would break the format, so it
  is stored as `#ESCAPED` plus JSON text, from which `unescape()` in
  `scripts/capture.py` restores the exact bytes. None has been seen so far. Real
  captures are never committed, because Delta's terms of use restrict republishing.
