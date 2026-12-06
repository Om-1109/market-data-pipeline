add_executable(mdp_build_info main.cpp)
target_link_libraries(mdp_build_info PRIVATE mdp::benchmark)
mdp_set_warnings(mdp_build_info)
