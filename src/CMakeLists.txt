# One library per module, linking only the modules it is allowed to use. The build
# does NOT enforce this: all modules share include/, and a static library may call
# a module it does not link if the final program links it (mdp_unit_tests links
# every module). Check new dependencies in review.
add_subdirectory(benchmark)
