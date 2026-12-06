# Third-party libraries, downloaded at configure time and pinned to an exact
# commit. A tag can be moved by the upstream project; a commit hash cannot, so
# every machine builds exactly the same dependency code.

include(FetchContent)

if(MDP_BUILD_TESTS)
    # Keep GoogleTest out of `cmake --install`.
    set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
    FetchContent_Declare(googletest
        GIT_REPOSITORY https://github.com/google/googletest.git
        GIT_TAG 063de7e9578f82b369302001269680b4b1553359 # v1.18.0
        # SYSTEM marks its headers as system headers: our strict warnings are
        # not reported for code we do not own.
        SYSTEM)
    FetchContent_MakeAvailable(googletest)
endif()

if(MDP_BUILD_BENCHMARKS)
    set(BENCHMARK_ENABLE_TESTING OFF CACHE BOOL "" FORCE)
    set(BENCHMARK_ENABLE_GTEST_TESTS OFF CACHE BOOL "" FORCE)
    set(BENCHMARK_ENABLE_INSTALL OFF CACHE BOOL "" FORCE)
    # Do not let a newer compiler's new warnings break their code.
    set(BENCHMARK_ENABLE_WERROR OFF CACHE BOOL "" FORCE)
    FetchContent_Declare(benchmark
        GIT_REPOSITORY https://github.com/google/benchmark.git
        GIT_TAG a6b4a9f00b36c19af9997d68a1cf6e0b5b3d032c # v1.10.0
        SYSTEM)
    FetchContent_MakeAvailable(benchmark)
endif()
