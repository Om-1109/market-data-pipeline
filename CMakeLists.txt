# 3.25: needed for CMakePresets.json version 6 and FetchContent's SYSTEM option.
cmake_minimum_required(VERSION 3.25)

project(market_data_pipeline
    VERSION 0.1.0
    DESCRIPTION "Low-latency market-data pipeline"
    LANGUAGES CXX)

# C++20 exactly: no silent fallback to an older standard, and no GNU extensions
# (-std=c++20, not -std=gnu++20) so the code stays portable between compilers.
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Writes build/<preset>/compile_commands.json, which clang-tidy and editors read.
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

option(MDP_BUILD_TESTS "Build the test suite" ON)
option(MDP_BUILD_BENCHMARKS "Build the benchmarks" ON)

list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")
include(CompilerWarnings)
# Sanitizers must be set BEFORE dependencies so GoogleTest is instrumented too.
include(Sanitizers)
include(Dependencies)

add_subdirectory(src)
add_subdirectory(tools)

if(MDP_BUILD_TESTS)
    enable_testing()
    add_subdirectory(tests)
endif()

if(MDP_BUILD_BENCHMARKS)
    add_subdirectory(bench)
endif()
