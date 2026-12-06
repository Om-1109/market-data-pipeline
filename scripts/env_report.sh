#!/usr/bin/env bash
# Prints the machine, OS and toolchain details that every benchmark result must
# state (docs/benchmark-results.md). Read-only: it changes nothing on the system.
#
# Usage: scripts/env_report.sh [build-dir]
#   build-dir (optional), e.g. build/gcc-release: also prints that build's settings.
set -u

section() { printf '\n== %s ==\n' "$1"; }
show() { printf '%-22s %s\n' "$1:" "$2"; }
first_line() { "$@" 2>&1 | head -n 1; }

section "Run"
show "date (UTC)" "$(date -u '+%Y-%m-%d %H:%M:%S')"
show "git commit" "$(git rev-parse --short HEAD 2>/dev/null || echo 'not a git checkout')"
show "uncommitted changes" "$(git status --porcelain 2>/dev/null | wc -l | tr -d ' ') files"

section "OS"
show "distribution" "$(grep -oP '(?<=^PRETTY_NAME=").*(?="$)' /etc/os-release)"
show "kernel" "$(uname -r)"
if grep -qi microsoft /proc/version; then
    show "virtualisation" "WSL2: CPU topology, frequency and pinning are controlled by Windows"
else
    show "virtualisation" "$(systemd-detect-virt 2>/dev/null || echo 'unknown')"
fi

section "CPU"
show "model" "$(lscpu | grep -m1 'Model name' | sed 's/.*: *//')"
show "logical CPUs" "$(nproc --all)"
show "threads per core" "$(lscpu | grep -m1 'Thread(s) per core' | sed 's/.*: *//')"
show "clock source" "$(cat /sys/devices/system/clocksource/clocksource0/current_clocksource 2>/dev/null || echo unavailable)"
if [ -r /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor ]; then
    show "frequency governor" "$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor)"
else
    show "frequency governor" "not visible to Linux (set by host/firmware)"
fi
show "constant_tsc flag" "$(grep -qw constant_tsc /proc/cpuinfo && echo yes || echo no)"

section "Memory and load"
show "RAM total" "$(free -h | awk '/^Mem:/ {print $2}')"
show "load average" "$(cut -d' ' -f1-3 /proc/loadavg)"

section "Toolchain"
for tool in g++ clang++ cmake ninja clang-format clang-tidy; do
    if command -v "$tool" >/dev/null 2>&1; then
        show "$tool" "$(first_line "$tool" --version)"
    else
        show "$tool" "not installed"
    fi
done

section "perf"
if command -v perf >/dev/null 2>&1 && perf --version >/dev/null 2>&1; then
    show "perf version" "$(first_line perf --version)"
    show "perf_event_paranoid" "$(cat /proc/sys/kernel/perf_event_paranoid 2>/dev/null)"
    # Software events (task-clock) work almost everywhere; hardware events
    # (cycles, instructions) need the CPU's counters, which VMs often hide.
    # With -x, perf prints CSV lines like "0.41,msec,task-clock,..." or
    # "<not supported>,,cycles,...".
    counters=$(perf stat -x, -e task-clock,cycles,instructions true 2>&1 >/dev/null)
    for event in task-clock cycles instructions; do
        line=$(grep -m1 "$event" <<<"$counters")
        if [ -z "$line" ]; then
            show "$event" "unknown: $(head -n 1 <<<"$counters")"
        elif [[ "$line" == "<not"* ]]; then
            show "$event" "NOT available (${line%%,*})"
        else
            show "$event" "available"
        fi
    done
else
    show "perf" "not installed or not working for this kernel"
fi

if [ $# -ge 1 ]; then
    section "Build ($1)"
    if [ -x "$1/tools/build_info/mdp_build_info" ]; then
        "$1/tools/build_info/mdp_build_info"
    else
        echo "no mdp_build_info in $1 (build it first)"
    fi
fi
