#pragma once

#include <string_view>

// Namespace is mdp::bench, not mdp::benchmark: inside namespace mdp, the name
// `benchmark` would hide Google Benchmark's ::benchmark namespace and make
// code like `benchmark::State` resolve to the wrong thing.
namespace mdp::bench {

// How this binary was built. Every benchmark number must state its compiler
// and build settings (docs/benchmark-results.md), so the binary reports them
// itself rather than relying on someone remembering.
struct BuildInfo {
    std::string_view compiler;    // e.g. "GCC 15.2.0"
    std::string_view build_type;  // CMake build type, e.g. "Release"
    std::string_view sanitizers;  // e.g. "address,undefined"; empty if none
    long cpp_standard;            // value of __cplusplus, e.g. 202002
    bool assertions_enabled;      // true unless NDEBUG: a timing with asserts on is invalid
};

// [[nodiscard]]: calling this and ignoring the result is certainly a mistake,
// so the compiler warns about it.
[[nodiscard]] BuildInfo build_info() noexcept;

}  // namespace mdp::bench
