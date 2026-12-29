#!/usr/bin/env python3
"""Checks files written by record.py and describes what is in them.

    .venv/bin/python scripts/verify_capture.py data/raw/*.gz

Files are read as one stream, in the order given. Exits 1 if it finds a problem.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from capture import (
    CHANNEL,
    CONNECT,
    DISCONNECT,
    ESCAPED,
    GAP,
    checksum,
    read_entries,
    unescape,
)


def seconds(ns: int) -> str:
    return f"{ns / 1e9:.1f} s"


def decimals(text: str) -> int:
    return len(text.partition(".")[2])


@dataclass
class Silence:
    """The longest time without a message. Time spent disconnected does not count."""

    longest: int = 0
    where: str = "-"
    last: int | None = None

    def message(self, ns: int, where: str) -> None:
        if self.last is not None and ns - self.last > self.longest:
            self.longest, self.where = ns - self.last, where
        self.last = ns

    def end(self, ns: int, where: str) -> None:
        """The connection or the capture ended: the silence since the last message counts too."""
        self.message(ns, where)
        self.last = None


@dataclass
class Symbol:
    messages: Counter = field(default_factory=Counter)  # by action
    last_seq: int | None = None
    gaps: int = 0
    silence: Silence = field(default_factory=Silence)
    price_decimals: Counter = field(default_factory=Counter)
    price_examples: dict = field(default_factory=dict)  # decimals -> where it was first seen
    size_decimals: Counter = field(default_factory=Counter)
    prices_ending_in_zero: int = 0
    good_checksums: int = 0

    def usual_decimals(self) -> int:
        return self.price_decimals.most_common(1)[0][0]


@dataclass
class Report:
    symbols: dict = field(default_factory=lambda: defaultdict(Symbol))
    other_types: Counter = field(default_factory=Counter)
    problems: list = field(default_factory=list)
    connects: int = 0
    disconnects: int = 0
    first_ns: int | None = None
    last_ns: int | None = None
    disconnected_ns: int = 0
    silence: Silence = field(default_factory=Silence)


def examine(paths: list[Path]) -> Report:
    report = Report()
    connected = False
    previous_ns = None

    def end_connection(ns: int, where: str) -> None:
        report.silence.end(ns, where)
        for symbol in report.symbols.values():
            symbol.silence.end(ns, where)
            symbol.last_seq = None  # the next connection starts from nothing

    for where, ns, payload in read_entries(paths):
        if ns is None:
            report.problems.append(f"{where}: broken line: {payload[:120]!r}")
            continue
        report.first_ns = ns if report.first_ns is None else report.first_ns
        previous_ns, report.last_ns = report.last_ns, ns
        last_where = where
        if payload == CONNECT:
            if connected:
                report.problems.append(f"{where}: the recorder was killed before this line")
                end_connection(previous_ns, where)
            report.connects += 1
            connected = True
            # The entry before this one is the last sign of the previous connection.
            report.disconnected_ns += 0 if previous_ns is None else ns - previous_ns
        elif payload == DISCONNECT:
            report.disconnects += 1
            connected = False
            end_connection(ns, where)
        elif payload.startswith(GAP + b" "):
            pass  # the recorder's own note; we look for gaps ourselves
        elif payload.startswith(b"#") and not payload.startswith(ESCAPED + b" "):
            report.problems.append(f"{where}: unknown marker {payload[:60]!r}")
        else:
            report.silence.message(ns, where)
            try:
                if payload.startswith(ESCAPED):
                    payload = unescape(payload)
                    report.problems.append(
                        f"{where}: the message contained a line break: {payload[:120]!r}"
                    )
                examine_message(report, where, ns, json.loads(payload))
            except (ValueError, LookupError, TypeError, AttributeError) as error:
                report.problems.append(f"{where}: cannot interpret ({error!r}): {payload[:120]!r}")
    if report.last_ns is not None:
        end_connection(report.last_ns, last_where)
    return report


def examine_message(report: Report, where: str, ns: int, message: dict) -> None:
    if message["type"] != CHANNEL:
        report.other_types[message["type"]] += 1
        for channel in message.get("channels", []):
            if "error" in channel:
                report.problems.append(f"{where}: subscription rejected: {channel}")
        return
    action = message["action"]
    if action == "error":
        report.symbols[message["symbol"]].messages[action] += 1
        report.problems.append(f"{where}: server error: {message}")
        return
    symbol = report.symbols[message["sy"]]
    symbol.messages[action] += 1
    symbol.silence.message(ns, where)

    seq = message["seq"]
    if action != "snapshot" and symbol.last_seq is not None and seq != symbol.last_seq + 1:
        symbol.gaps += 1
        report.problems.append(
            f"{where}: seq gap on {message['sy']}: expected {symbol.last_seq + 1}, got {seq}"
        )
    symbol.last_seq = seq

    for price, size in message["a"] + message["b"]:
        if not (isinstance(price, str) and isinstance(size, str)):
            raise TypeError(f"price and size are not both text: {price!r}, {size!r}")
        symbol.price_decimals[decimals(price)] += 1
        symbol.price_examples.setdefault(decimals(price), f"{price} at {where}")
        symbol.size_decimals[decimals(size)] += 1
        symbol.prices_ending_in_zero += "." in price and price.endswith("0")

    if action == "snapshot":
        if checksum(message["a"], message["b"]) == message["cs"]:
            symbol.good_checksums += 1
        else:
            report.problems.append(f"{where}: wrong snapshot checksum on {message['sy']}")


def add_price_format_problems(report: Report) -> None:
    """The C++ code stores a price as an integer and rebuilds its text with a fixed number of
    decimals. A price sent with fewer (or more) would come back as different text, and the
    checksum is computed from the text."""
    found = []
    for name, symbol in sorted(report.symbols.items()):
        if not symbol.price_decimals:
            continue
        usual = symbol.usual_decimals()
        for count, times in sorted(symbol.price_decimals.items()):
            if count != usual:
                kind = "fewer" if count < usual else "more"
                found.append(
                    f"{name}: {times} prices with {kind} decimals than usual ({count}, not {usual}),"
                    f" for example {symbol.price_examples[count]}"
                )
    # At the front, because only the beginning of a long list is shown.
    report.problems[:0] = found


def show(report: Report) -> None:
    if report.first_ns is None:
        print("no entries")
        return
    start, end = (datetime.fromtimestamp(ns / 1e9, UTC) for ns in (report.first_ns, report.last_ns))
    print(f"time covered      {start:%Y-%m-%d %H:%M:%S} to {end:%Y-%m-%d %H:%M:%S} UTC,"
          f" {seconds(report.last_ns - report.first_ns)}")
    print(f"connections       {report.connects} opened, {report.disconnects} closed,"
          f" {seconds(report.disconnected_ns)} disconnected in between")
    print(f"longest silence   {seconds(report.silence.longest)} before {report.silence.where}")
    print("other messages    " + (", ".join(f"{k}: {v}" for k, v in report.other_types.items()) or "none"))
    for name, symbol in sorted(report.symbols.items()):
        print(f"\n{name}")
        print("  messages        " + ", ".join(f"{k}: {v}" for k, v in symbol.messages.items()))
        print(f"  seq gaps        {symbol.gaps}")
        print(f"  longest silence {seconds(symbol.silence.longest)} before {symbol.silence.where}")
        print(f"  snapshots with a correct checksum: {symbol.good_checksums} of {symbol.messages['snapshot']}")
        prices = symbol.price_decimals.total()
        print("  price decimals  " + ", ".join(f"{d}: {n}" for d, n in sorted(symbol.price_decimals.items()))
              + f"  ({symbol.prices_ending_in_zero} of {prices} end in 0)")
        print("  size decimals   " + ", ".join(f"{d}: {n}" for d, n in sorted(symbol.size_decimals.items())))
    print()
    for problem in report.problems[:50]:
        print(f"PROBLEM {problem}")
    if len(report.problems) > 50:
        print(f"... and {len(report.problems) - 50} more problems")
    print(f"RESULT: {len(report.problems)} problems" if report.problems else "RESULT: OK, no problems")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check files written by record.py.")
    parser.add_argument("files", nargs="+", type=Path)
    report = examine(parser.parse_args().files)
    add_price_format_problems(report)
    show(report)
    return 1 if report.problems or report.first_ns is None else 0


if __name__ == "__main__":
    sys.exit(main())
