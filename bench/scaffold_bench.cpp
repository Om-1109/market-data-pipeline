// SCAFFOLD: proves Google Benchmark builds and runs. It is replaced when real
// benchmarks arrive; the number it prints means nothing.
#include <benchmark/benchmark.h>

#include <cstdint>
#include <numeric>
#include <string>
#include <vector>

#include "mdp/benchmark/build_info.hpp"

namespace {

void BM_SumVector(benchmark::State& state) {
    const auto size = static_cast<std::size_t>(state.range(0));
    const std::vector<std::int64_t> values(size, 1);
    // `_` is never read: each loop pass is one timed iteration.
    for ([[maybe_unused]] auto _ : state) {
        std::int64_t sum = std::accumulate(values.begin(), values.end(), std::int64_t{0});
        // The optimiser sees `sum` is never used and could delete the loop,
        // leaving us "measuring" nothing. DoNotOptimize forces it to exist.
        benchmark::DoNotOptimize(sum);
    }
    state.SetItemsProcessed(state.iterations() * state.range(0));
}
BENCHMARK(BM_SumVector)->Arg(1 << 10)->Arg(1 << 16);

}  // namespace

// Our own main() instead of benchmark_main: it adds the build settings to the
// benchmark's output, so every result carries its compiler and build type.
int main(int argc, char** argv) {
    const auto info = mdp::bench::build_info();
    benchmark::AddCustomContext("mdp_compiler", std::string(info.compiler));
    benchmark::AddCustomContext("mdp_build_type", std::string(info.build_type));
    benchmark::AddCustomContext("mdp_assertions", info.assertions_enabled ? "on" : "off");

    benchmark::Initialize(&argc, argv);
    if (benchmark::ReportUnrecognizedArguments(argc, argv)) {
        return 1;
    }
    benchmark::RunSpecifiedBenchmarks();
    benchmark::Shutdown();
    return 0;
}
