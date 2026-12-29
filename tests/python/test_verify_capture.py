"""Tests scripts/verify_capture.py on small made-up captures."""

import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fake_exchange import HEARTBEAT, SCRIPTS, ack, rejection, server_error, snapshot, update

from capture import checksum, escape, unescape
from verify_capture import add_price_format_problems, examine

SECOND = 1_000_000_000


class VerifyCaptureTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)

    def write(self, name: str, *lines: tuple[float, str]) -> Path:
        path = self.directory / name
        text = "".join(f"{int(second * SECOND)}\t{payload}\n" for second, payload in lines)
        path.write_bytes(gzip.compress(text.encode()) if name.endswith(".gz") else text.encode())
        return path

    def examine(self, *paths: Path):
        report = examine(paths)
        add_price_format_problems(report)
        return report

    def test_a_good_capture_over_two_files(self):
        first = self.write(
            "1.tsv.gz",
            (100, "#CONNECT"),
            (101, ack("BTCUSD")),
            (102, snapshot("BTCUSD", 7)),
            (103, update("BTCUSD", 8)),
        )
        second = self.write("2.tsv", (109, update("BTCUSD", 9)), (110, HEARTBEAT), (111, "#DISCONNECT"))
        report = self.examine(first, second)
        self.assertEqual(report.problems, [])
        btc = report.symbols["BTCUSD"]
        self.assertEqual(btc.messages, {"snapshot": 1, "update": 2})
        self.assertEqual(btc.good_checksums, 1)
        self.assertEqual(report.other_types, {"subscriptions": 1, "heartbeat": 1})
        self.assertEqual((report.connects, report.disconnects), (1, 1))
        self.assertEqual(report.last_ns - report.first_ns, 11 * SECOND)
        self.assertEqual((report.silence.longest, report.silence.where), (6 * SECOND, "2.tsv:1"))
        self.assertEqual(btc.price_decimals, {1: 4})
        self.assertEqual(btc.prices_ending_in_zero, 1)
        self.assertEqual(btc.size_decimals, {0: 4})

    def problems(self, *lines: tuple[float, str]) -> list[str]:
        return self.examine(self.write("x.tsv", *lines)).problems

    def test_a_gap_is_a_problem_but_not_across_connections(self):
        lines = [
            (1, "#CONNECT"),
            (2, snapshot("BTCUSD", 7)),
            (3, update("BTCUSD", 9)),
            (3, "#GAP BTCUSD 8 9"),
            (4, snapshot("BTCUSD", 700)),
            (5, "#DISCONNECT"),
            (25, "#CONNECT"),
            (26, update("BTCUSD", 1)),
        ]
        self.assertEqual(self.problems(*lines), ["x.tsv:3: seq gap on BTCUSD: expected 8, got 9"])
        report = self.examine(self.directory / "x.tsv")
        self.assertEqual(report.disconnected_ns, 20 * SECOND)
        self.assertEqual(report.silence.longest, 1 * SECOND, "time disconnected is not silence")

    def test_a_repeated_seq_is_a_gap(self):
        found = self.problems((1, snapshot("BTCUSD", 7)), (2, update("BTCUSD", 7)))
        self.assertEqual(found, ["x.tsv:2: seq gap on BTCUSD: expected 8, got 7"])

    def test_a_message_with_a_line_break_is_reported_and_still_checked(self):
        text = update("BTCUSD", 8).replace(", ", ",\n").encode()
        path = self.write(
            "x.tsv", (1, snapshot("BTCUSD", 7)), (2, escape(text).decode()), (3, update("BTCUSD", 9))
        )
        report = self.examine(path)
        self.assertEqual(report.symbols["BTCUSD"].messages, {"snapshot": 1, "update": 2})
        (problem,) = report.problems  # and no gap
        self.assertIn("x.tsv:2: the message contained a line break", problem)

    def test_a_damaged_escaped_message_is_a_problem(self):
        (problem,) = self.problems((1, '#ESCAPED "cut off'))
        self.assertIn("cannot interpret", problem)

    def test_silence_until_the_end_of_a_connection_counts(self):
        lines = [
            (1, "#CONNECT"),
            (2, snapshot("BTCUSD", 7)),
            (5, HEARTBEAT),
            (9, HEARTBEAT),
            (15, "#DISCONNECT"),  # 6 s after the last message, 13 s after the last BTCUSD message
            (35, "#CONNECT"),
            (36, snapshot("BTCUSD", 7)),
            (38, update("BTCUSD", 8)),
        ]
        report = self.examine(self.write("x.tsv", *lines))
        self.assertEqual((report.silence.longest, report.silence.where), (6 * SECOND, "x.tsv:5"))
        self.assertEqual(report.symbols["BTCUSD"].silence.longest, 13 * SECOND)
        # The capture can also end without #DISCONNECT, while one symbol has long been silent.
        lines += [(60, HEARTBEAT)]
        report = self.examine(self.write("x.tsv", *lines))
        self.assertEqual(report.symbols["BTCUSD"].silence.longest, 22 * SECOND)

    def test_disconnected_time_is_added_up_also_after_a_kill(self):
        report = self.examine(
            self.write(
                "x.tsv",
                (1, "#CONNECT"),
                (6, "#DISCONNECT"),
                (25, "#CONNECT"),  # 19 s
                (27, HEARTBEAT),  # and killed here
                (30, "#CONNECT"),  # 3 s
                (31, "#DISCONNECT"),
                (41, "#CONNECT"),  # 10 s
            )
        )
        self.assertEqual(report.disconnected_ns, 32 * SECOND)

    def test_a_wrong_snapshot_checksum_is_a_problem(self):
        broken = json.loads(snapshot("BTCUSD", 7))
        broken["a"][0][1] = "8"
        (problem,) = self.problems((1, json.dumps(broken)))
        self.assertEqual(problem, "x.tsv:1: wrong snapshot checksum on BTCUSD")

    def test_prices_with_fewer_or_more_decimals_than_usual_are_problems(self):
        asks = [("100.0", "1"), ("100.5", "1"), ("101", "1"), ("101.25", "1")]
        found = self.problems((1, snapshot("BTCUSD", 7, asks=asks, bids=())))
        self.assertEqual(
            found,
            [
                "BTCUSD: 1 prices with fewer decimals than usual (0, not 1), for example 101 at x.tsv:1",
                "BTCUSD: 1 prices with more decimals than usual (2, not 1), for example 101.25 at x.tsv:1",
            ],
        )

    def test_symbols_may_differ_in_their_decimals(self):
        eth = snapshot("ETHUSD", 1, asks=[("10.25", "1")], bids=[("10.20", "1")])
        self.assertEqual(self.problems((1, snapshot("BTCUSD", 1)), (2, eth)), [])

    def test_broken_lines_and_messages_are_problems(self):
        path = self.directory / "x.tsv"
        path.write_bytes(
            b"no tab here\n"
            b"12x\t{}\n"
            b"1\tnot json\n"
            b'2\t{"no":"type"}\n'
            b"3\t#WHAT\n"
            b'4\t{"type":"ob_updates","action":"update","sy":"X","seq":1,"a":[[1.5,2]],"b":[]}\n'
            b'5\t{"a":[["48'  # the recorder was killed here
        )
        found = self.examine(path).problems
        self.assertEqual([problem.partition(": ")[0] for problem in found], [f"x.tsv:{n}" for n in range(1, 8)])
        self.assertIn("price and size are not both text", found[5])

    def test_a_damaged_gzip_file_is_a_problem(self):
        path = self.write("x.tsv.gz", *[(n, HEARTBEAT) for n in range(500)])
        path.write_bytes(path.read_bytes()[:-20])
        (problem,) = self.examine(path).problems
        self.assertIn("damaged gzip file", problem)

    def test_a_gzip_file_damaged_in_the_middle_is_a_problem(self):
        path = self.write("x.tsv.gz", *[(n, HEARTBEAT) for n in range(500)])
        damaged = bytearray(path.read_bytes())
        damaged[10] = 0xFF
        path.write_bytes(damaged)
        self.assertIn("damaged gzip file", self.examine(path).problems[0])

    def test_a_complete_message_without_its_line_break_is_a_problem(self):
        path = self.write("x.tsv", (1, HEARTBEAT))
        path.write_bytes(path.read_bytes().removesuffix(b"\n"))
        (problem,) = self.examine(path).problems
        self.assertIn("broken line", problem)

    def test_rejections_server_errors_and_kills_are_problems(self):
        found = self.problems(
            (1, "#CONNECT"), (2, rejection("made-up")), (3, server_error("BTCUSD")), (9, "#CONNECT")
        )
        self.assertEqual(len(found), 3)
        self.assertIn("made-up", found[0])
        self.assertIn("server error", found[1])
        self.assertIn("killed", found[2])

    def test_the_command_reports_success_and_failure(self):
        good = self.write("good.tsv", (1, "#CONNECT"), (2, snapshot("BTCUSD", 7)), (3, "#DISCONNECT"))
        bad = self.write("bad.tsv", (1, "garbage"))
        empty = self.write("empty.tsv")
        for path, code, text in [(good, 0, "RESULT: OK"), (bad, 1, "RESULT: 1 problems"), (empty, 1, "no entries")]:
            with self.subTest(path.name):
                command = [sys.executable, SCRIPTS / "verify_capture.py", path]
                result = subprocess.run(command, capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn(text, result.stdout)


    def test_the_command_prints_gaps_and_price_formats_even_after_many_problems(self):
        lines = [(1, snapshot("BTCUSD", 7, bids=[("100.0", "1"), ("99", "1")]))]
        lines += [(n, update("BTCUSD", 10 * n)) for n in range(2, 102)]
        command = [sys.executable, SCRIPTS / "verify_capture.py", self.write("x.tsv", *lines)]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("snapshot: 1, update: 100", result.stdout)
        self.assertIn("seq gaps        100\n", result.stdout)
        self.assertIn("PROBLEM BTCUSD: 1 prices with fewer decimals than usual", result.stdout)
        self.assertIn("... and 51 more problems", result.stdout)


class EscapeTest(unittest.TestCase):
    def test_every_byte_survives_on_one_line(self):
        for raw in (bytes(range(256)), b"\n", b'"\\\n\\n', "\u20b9\n\U0001f600".encode(), b"\xed\xb2\x80\n"):
            saved = escape(raw)
            self.assertNotIn(b"\n", saved)
            self.assertEqual(unescape(saved), raw)


class ChecksumTest(unittest.TestCase):
    def test_known_value(self):
        asks = [("16919.0", "1087"), ("16919.5", "1193"), ("16920.0", "510")]
        bids = [("16918.0", "602"), ("16917.5", "1792"), ("16917.0", "2039")]
        self.assertEqual(checksum(asks, bids), 2178756498)

    def test_only_the_best_ten_levels_count(self):
        levels = [(str(n), "1") for n in range(10)]
        self.assertEqual(checksum(levels, levels), checksum(levels + [("99", "9")], levels + [("99", "9")]))
        self.assertNotEqual(checksum(levels, levels), checksum(levels[:9], levels))


if __name__ == "__main__":
    unittest.main()
