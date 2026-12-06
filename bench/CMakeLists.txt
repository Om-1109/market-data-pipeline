add_executable(mdp_microbench scaffold_bench.cpp)
target_link_libraries(mdp_microbench PRIVATE mdp::benchmark benchmark::benchmark)
mdp_set_warnings(mdp_microbench)
