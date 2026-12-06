add_library(mdp_benchmark build_info.cpp)
# The alias gives a namespaced name: a typo in `mdp::benchmark` is a configure
# error, while a typo in a plain name would silently become a linker flag.
add_library(mdp::benchmark ALIAS mdp_benchmark)

target_include_directories(mdp_benchmark PUBLIC ${PROJECT_SOURCE_DIR}/include)
mdp_set_warnings(mdp_benchmark)

# CMake writes sanitizer lists as "address;undefined"; report them comma-separated.
string(REPLACE ";" "," mdp_sanitizer_string "${MDP_SANITIZER}")
target_compile_definitions(mdp_benchmark PRIVATE
    "MDP_BUILD_TYPE=\"${CMAKE_BUILD_TYPE}\""
    "MDP_SANITIZERS=\"${mdp_sanitizer_string}\"")
