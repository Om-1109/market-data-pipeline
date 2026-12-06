# One library per module. A module may only use modules it links to, so an
# include from a forbidden module (e.g. book -> feed) fails to build.
add_subdirectory(benchmark)
