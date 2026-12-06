# Benchmark results

No results yet. Every result recorded here must include:

- **Machine:** CPU model, cores/threads, RAM, laptop or desktop
- **OS:** distribution, kernel, native Linux or WSL2
- **Power:** plugged in? Windows power mode? 
- **Build:** compiler and version, preset, flags (output of `scripts/env_report.sh <build-dir>`)
- **Conditions:** other programs running? thread pinning used?
- **Method:** warm-up, number of runs, which statistic is reported
- **Results:** p50, p99, p99.9, max, messages/second, with the run-to-run spread

On the main dev machine (WSL2 on a hybrid P-core/E-core laptop CPU), absolute
latency numbers are labelled "WSL2 laptop" and are not comparable to bare-metal
Linux. Comparisons of A against B, run back to back under identical
conditions, are the trustworthy kind of result there.
