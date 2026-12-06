# Sanitizers: compiler-inserted runtime checks.
#   address   (ASan)  out-of-bounds access, use-after-free, leaks
#   undefined (UBSan) signed overflow, misaligned access, bad shifts, ...
#   thread    (TSan)  data races between threads
# ASan and TSan cannot be combined (they both take over memory layout), which is
# why they are separate presets.
#
# Why GLOBAL flags (unlike warnings): every object file, including GoogleTest,
# must be instrumented. TSan in particular reports false races if some code
# is not instrumented.

set(MDP_SANITIZER "" CACHE STRING "Sanitizers: empty, 'address;undefined' or 'thread'")

if(MDP_SANITIZER)
    if("thread" IN_LIST MDP_SANITIZER AND "address" IN_LIST MDP_SANITIZER)
        message(FATAL_ERROR "ASan and TSan cannot be used together")
    endif()
    list(JOIN MDP_SANITIZER "," sanitizer_list)
    message(STATUS "Sanitizers enabled: ${sanitizer_list}")
    add_compile_options(
        -fsanitize=${sanitizer_list}
        # Readable stack traces in sanitizer reports.
        -fno-omit-frame-pointer
        -g)
    if("undefined" IN_LIST MDP_SANITIZER)
        # By default UBSan prints a warning and CONTINUES, so a test could pass
        # while undefined behaviour happened. Make it fail the program instead.
        add_compile_options(-fno-sanitize-recover=all)
    endif()
    add_link_options(-fsanitize=${sanitizer_list})
endif()
