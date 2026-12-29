#!/usr/bin/env python3
"""Checks files written by record.py and describes what is in them.

    .venv/bin/python scripts/verify_capture.py data/raw/ob_updates_*

This includes the .tsv file that a crash leaves behind. Files are read as one stream, in the order
given. Exits 1 if it finds a problem; warnings do not change the exit code.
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


# A larger step back is not a normal correction of the system clock.
SMALL_CLOCK_CORRECTION = 60 * 1_000_000_000
# The recorder gives up waiting for a snapshot after this time. It normally takes under a second.
LATE_SNAPSHOT = 30 * 1_000_000_000
LONG_SILENCE = 60 * 1_000_000_000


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
class Connection:
    start: str | None  # where it was opened; None: before the first file
    opened_ns: int | None = None
    expected: set = field(default_factory=set)  # symbols that should get a snapshot
    snapshots: set = field(default_factory=set)  # symbols that did


@dataclass
class Report:
    symbols: dict = field(default_factory=lambda: defaultdict(Symbol))
    other_types: Counter = field(default_factory=Counter)
    problems: list = field(default_factory=list)  # the capture is not good
    warnings: list = field(default_factory=list)  # worth a look, but can be harmless
    connects: int = 0
    disconnects: int = 0
    first_ns: int | None = None
    last_ns: int | None = None
    disconnected_ns: int = 0
    silence: Silence = field(default_factory=Silence)


def examine(paths: list[Path]) -> Report:
    report = Report()
    connection: Connection | None = None  # None: not connected
    previous_ns = None
    where = "-"

    def end_connection(ns: int, where: str) -> None:
        if connection is None:
            return
        report.silence.end(ns, where)
        for symbol in report.symbols.values():
            symbol.silence.end(ns, where)
            symbol.last_seq = None  # the next connection starts from nothing
        if connection.start is None:
            return  # its snapshots may be in an earlier file
        missing = sorted(connection.expected - connection.snapshots)
        if missing or not connection.snapshots:
            report.problems.append(
                f"{connection.start}: no snapshot {'of ' + ', '.join(missing) if missing else 'at all'}"
                " in the connection that starts here"
            )

    for path in paths:
        if path.suffix == ".gz" and path.with_suffix("") in paths:
            # gzip deletes the original last, so if both exist, only the original is complete.
            report.warnings.append(f"{path.name}: skipped, its compression was interrupted")
            continue
        entries = 0
        file_begins = True
        for entries, (where, ns, payload) in enumerate(read_entries([path]), start=1):
            if ns is None:
                report.problems.append(f"{where}: broken line: {payload[:120]!r}")
                continue

            if previous_ns is not None and ns < previous_ns:
                back = f"{seconds(previous_ns - ns)}"
                if file_begins:
                    report.problems.append(
                        f"{where}: the files overlap or are in the wrong order: this one starts"
                        f" {back} before the end of the one before. Other problems may be false"
                    )
                    end_connection(previous_ns, where)
                    connection = previous_ns = None
                elif previous_ns - ns <= SMALL_CLOCK_CORRECTION:
                    report.warnings.append(f"{where}: the clock went back by {back}")
                else:
                    report.problems.append(f"{where}: the clock went back by {back}")
            file_begins = False
            report.first_ns = ns if report.first_ns is None else min(ns, report.first_ns)
            report.last_ns = ns if report.last_ns is None else max(ns, report.last_ns)

            if payload == CONNECT:
                if connection is not None:
                    report.problems.append(f"{where}: the recorder was killed before this line")
                    end_connection(previous_ns, where)
                if previous_ns is not None:
                    # The entry before this one is the last sign of the previous connection.
                    report.disconnected_ns += max(0, ns - previous_ns)
                report.connects += 1
                connection = Connection(where, opened_ns=ns)
                report.silence.last = ns
                for name, symbol in report.symbols.items():
                    symbol.silence.last = ns
                    connection.expected.add(name)
            elif payload == DISCONNECT:
                report.disconnects += 1
                end_connection(ns, where)
                connection = None
            else:
                if connection is None:  # it began before the first file
                    connection = Connection(start=None if previous_ns is None else where)
                if payload.startswith(GAP + b" "):
                    pass  # the recorder's own note; we look for gaps ourselves
                elif payload.startswith(b"#") and not payload.startswith(ESCAPED + b" "):
                    report.problems.append(f"{where}: unknown marker {payload[:60]!r}")
                else:
                    examine_payload(report, connection, where, ns, payload)
            previous_ns = ns
        if entries == 0:
            report.problems.append(f"{path.name}: the file is empty")

    if connection is not None:
        end_connection(previous_ns, where)
        report.warnings.append(
            f"{where}: the capture ends here without #DISCONNECT: the recorder was killed, is still"
            " running, or a later file is missing"
        )
    silences = [("at all", report.silence)]
    silences += [(f"about {name}", symbol.silence) for name, symbol in sorted(report.symbols.items())]
    for what, silence in silences:
        if silence.longest > LONG_SILENCE:
            report.warnings.append(
                f"{silence.where}: no message {what} for {seconds(silence.longest)} before this line"
            )
    return report


def examine_payload(
    report: Report, connection: Connection, where: str, ns: int, payload: bytes
) -> None:
    report.silence.message(ns, where)
    try:
        if payload.startswith(ESCAPED):
            payload = unescape(payload)
            report.problems.append(f"{where}: the message contained a line break: {payload[:120]!r}")
        examine_message(report, connection, where, ns, json.loads(payload))
    except (ValueError, LookupError, TypeError, AttributeError, RecursionError) as error:
        report.problems.append(f"{where}: cannot interpret ({error!r}): {payload[:120]!r}")


def examine_message(
    report: Report, connection: Connection, where: str, ns: int, message: dict
) -> None:
    if message["type"] != CHANNEL:
        report.other_types[message["type"]] += 1
        for channel in message.get("channels", []):
            if "error" in channel:
                report.problems.append(f"{where}: subscription rejected: {channel}")
            elif message["type"] == "subscriptions" and channel["name"] == CHANNEL:
                for name in channel["symbols"]:
                    connection.expected.add(name)
                    if report.symbols[name].silence.last is None:
                        report.symbols[name].silence.last = ns  # from now on we wait for it
        return
    action = message["action"]
    if action == "error":
        report.symbols[message["symbol"]].messages[action] += 1
        report.problems.append(f"{where}: server error: {message}")
        return
    symbol = report.symbols[message["sy"]]
    symbol.messages[action] += 1
    symbol.silence.message(ns, where)
    if action == "snapshot" and message["sy"] not in connection.snapshots:
        waited = 0 if connection.opened_ns is None else ns - connection.opened_ns
        if waited > LATE_SNAPSHOT:
            report.problems.append(
                f"{where}: the first snapshot of {message['sy']} came {seconds(waited)} after connecting"
            )
    (connection.snapshots if action == "snapshot" else connection.expected).add(message["sy"])

    seq = message["seq"]
    if action == "snapshot" and symbol.last_seq is not None and seq > symbol.last_seq:
        # A snapshot repeats the seq of the last update, so a higher one means lost updates.
        symbol.gaps += 1
        lost = seq - symbol.last_seq
        report.problems.append(
            f"{where}: seq gap on {message['sy']}: {lost} updates lost before this snapshot"
        )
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
    else:
        show_contents(report)
    print()
    for title, found in (("WARNING", report.warnings), ("PROBLEM", report.problems)):
        for text in found[:50]:
            print(f"{title} {text}")
        if len(found) > 50:
            print(f"... and {len(found) - 50} more {title.lower()}s")
    result = f"{len(report.problems)} problems" if report.problems else "OK, no problems"
    print(f"RESULT: {result}" + (f", {len(report.warnings)} warnings" if report.warnings else ""))


def show_contents(report: Report) -> None:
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Check files written by record.py.")
    parser.add_argument("files", nargs="+", type=Path)
    report = examine(parser.parse_args().files)
    add_price_format_problems(report)
    show(report)
    return 1 if report.problems or report.first_ns is None else 0


if __name__ == "__main__":
    sys.exit(main())
