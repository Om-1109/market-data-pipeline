#include "mdp/benchmark/build_info.hpp"

// MDP_BUILD_TYPE and MDP_SANITIZERS come from CMake
// (src/benchmark/CMakeLists.txt). Defaults keep the file compilable alone.
#ifndef MDP_BUILD_TYPE
#define MDP_BUILD_TYPE "unknown"
#endif
#ifndef MDP_SANITIZERS
#define MDP_SANITIZERS ""
#endif

namespace mdp::bench {
namespace {

// Clang also defines __GNUC__, so it must be checked first.
#if defined(__clang__)
constexpr std::string_view kCompiler = "Clang " __clang_version__;
#elif defined(__GNUC__)
constexpr std::string_view kCompiler = "GCC " __VERSION__;
#else
constexpr std::string_view kCompiler = "unknown compiler";
#endif

#ifdef NDEBUG
constexpr bool kAssertionsEnabled = false;
#else
constexpr bool kAssertionsEnabled = true;
#endif

}  // namespace

BuildInfo build_info() noexcept {
    return BuildInfo{
        .compiler = kCompiler,
        .build_type = MDP_BUILD_TYPE,
        .sanitizers = MDP_SANITIZERS,
        .cpp_standard = __cplusplus,
        .assertions_enabled = kAssertionsEnabled,
    };
}

}  // namespace mdp::bench
