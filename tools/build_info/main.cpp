// Prints how this build was configured. scripts/env_report.sh runs it so that
// machine details and build details are recorded together.
#include <iostream>

#include "mdp/benchmark/build_info.hpp"

int main() {
    const mdp::bench::BuildInfo info = mdp::bench::build_info();
    std::cout << "compiler:   " << info.compiler << '\n'
              << "build type: " << info.build_type << '\n'
              << "sanitizers: " << (info.sanitizers.empty() ? "none" : info.sanitizers) << '\n'
              << "__cplusplus: " << info.cpp_standard << '\n'
              << "assertions: " << (info.assertions_enabled ? "on" : "off") << '\n';
    return 0;
}
