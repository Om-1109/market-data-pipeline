#include "mdp/benchmark/build_info.hpp"

#include <gtest/gtest.h>

namespace {

TEST(BuildInfo, CompiledAsCpp20OrNewer) {
    // 202002 is the value of __cplusplus defined by the C++20 standard.
    EXPECT_GE(mdp::bench::build_info().cpp_standard, 202002L);
}

TEST(BuildInfo, NamesTheCompilerAndBuildType) {
    const auto info = mdp::bench::build_info();
    EXPECT_FALSE(info.compiler.empty());
    EXPECT_FALSE(info.build_type.empty());
}

TEST(BuildInfo, ReleaseBuildsHaveAssertionsOff) {
    // Guards against a misconfigured Release build: benchmarking with
    // assertions enabled would produce misleading numbers.
    const auto info = mdp::bench::build_info();
    if (info.build_type == "Release") {
        EXPECT_FALSE(info.assertions_enabled);
    } else {
        GTEST_SKIP() << "only meaningful for Release builds";
    }
}

}  // namespace
