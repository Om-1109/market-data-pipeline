include(GoogleTest)

# All unit tests go into one executable; new test files are added to this list.
add_executable(mdp_unit_tests
    unit/benchmark/build_info_test.cpp)
target_link_libraries(mdp_unit_tests PRIVATE mdp::benchmark GTest::gtest_main)
mdp_set_warnings(mdp_unit_tests)

# Registers each TEST() with CTest. PRE_TEST: the list of tests is read when
# ctest runs (with the test preset's sanitizer settings), not during the build.
gtest_discover_tests(mdp_unit_tests DISCOVERY_MODE PRE_TEST)
