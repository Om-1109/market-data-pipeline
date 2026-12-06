# Strict warnings for OUR targets only.
#
# Why a function applied per target instead of global add_compile_options():
# third-party code (GoogleTest, Google Benchmark) is not written for our flags,
# and -Werror would make a newer compiler break the build inside their code.

option(MDP_WARNINGS_AS_ERRORS "Treat compiler warnings as errors" ON)

function(mdp_set_warnings target)
    set(warnings
        -Wall
        -Wextra
        -Wpedantic
        # Implicit narrowing, e.g. a 64-bit price silently stored in 32 bits.
        -Wconversion
        # GCC's -Wconversion does NOT include sign conversions in C++ (Clang's
        # does). Adding it explicitly makes both compilers warn the same way.
        -Wsign-conversion
        # A local variable hiding another one is a classic source of bugs.
        -Wshadow
        # Casting away const or alignment is almost always a mistake here.
        -Wcast-qual
        -Wcast-align
        -Wold-style-cast
        -Wnon-virtual-dtor
        -Woverloaded-virtual
        -Wnull-dereference
        -Wdouble-promotion)
    if(MDP_WARNINGS_AS_ERRORS)
        list(APPEND warnings -Werror)
    endif()
    target_compile_options(${target} PRIVATE ${warnings})
endfunction()
