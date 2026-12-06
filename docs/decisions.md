# Design decisions

Each record: context, decision, alternatives considered, consequences.
Records are never deleted; a reversed decision gets a new record that
supersedes the old one.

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

- **Context:** Self-rated 0/3 on classes, pointers/references, templates, move
  semantics, threads and atomics. Stages 1, 2 and 9 depend on them.
- **Decision:** Three just-in-time study blocks (4h before Stage 1, 2h before
  Stage 2, 2h before Stage 9), based on learncpp.com where it fits, with
  exercises kept outside this repo. Total budget 84h → 92h.
- **Alternatives:** Learn while building: turns stages into copy-paste.
- **Consequences:** About 10% over the original budget before any overrun.
