"""Tests scripts/record.py against a fake exchange on this machine."""

import asyncio
import contextlib
import dataclasses
import gzip
import os
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fake_exchange import (
    HEARTBEAT,
    SCRIPTS,
    FakeExchange,
    ack,
    rejection,
    server_error,
    snapshot,
    update,
)

import record
from capture import CONNECT, DISCONNECT, ESCAPED, read_entries, unescape
from record import (
    HOUR_NS,
    CaptureWriter,
    Recorder,
    Subscription,
    SubscriptionProblem,
    Timing,
)

FAST = Timing(
    heartbeat_timeout=0.6,
    ack_timeout=0.4,
    snapshot_timeout=0.4,
    resubscribe_delay=0.1,
    first_retry=0.01,
    longest_retry=0.05,
    connect_spacing=0.02,
    too_many_requests=0.7,
    sync_every=0.05,
    stats_every=0.1,
    close_timeout=0.2,
)


async def healthy(client) -> None:
    await client.accept()
    await client.stay_alive()


async def closes(client) -> None:
    """Accepts, sends the snapshots, and closes the connection."""
    await client.accept()


class RecorderTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)

    def files(self) -> list[str]:
        return sorted(path.name for path in self.directory.iterdir())

    def payloads(self) -> list[bytes]:
        paths = sorted(self.directory.iterdir())
        entries = list(read_entries(paths))
        self.assertNotIn(None, [entry.ns for entry in entries], "broken line in the capture")
        return [entry.payload for entry in entries]

    @contextlib.asynccontextmanager
    async def recording(self, exchange, symbols=("BTCUSD",), timing=FAST):
        """Runs a recorder. Yields it with a function that waits for a condition."""
        recorder = Recorder(list(symbols), self.directory, exchange.url, timing)
        task = asyncio.create_task(recorder.run())

        async def until(condition):
            async with asyncio.timeout(10):
                while not condition():
                    if task.done():
                        task.result()  # raises the recorder's own error, if it has one
                        self.fail("the recorder stopped by itself")
                    await asyncio.sleep(0.01)

        try:
            yield recorder, until
        finally:
            recorder.stop()
            await asyncio.wait_for(asyncio.wait([task]), 10)
        await task

    # --- what gets written

    async def test_messages_are_saved_exactly_as_received(self):
        odd = [
            '{ "type" : "heartbeat" ,\t"x" : "\\u20b9 and \u20b9" }',  # spaces, a tab, two rupee signs
            ' \t{"type":"heartbeat"} \r',  # spaces and a carriage return at the ends
            '{"type":"brand_new_type"}',
            "this is not JSON",
            '["neither", "is", "this", "an", "object"]',
            '{"type":"ob_updates","action":"update"}',  # fields missing
        ]

        async def script(client):
            await client.accept()
            await client.send(*odd)
            await client.stay_alive()

        before = time.time_ns()
        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.messages > 2 + len(odd))
        payloads = self.payloads()
        self.assertEqual(payloads[0], CONNECT)
        self.assertEqual(payloads[-1], DISCONNECT)
        self.assertEqual(payloads[1:3], [ack("BTCUSD").encode(), snapshot("BTCUSD", 10).encode()])
        self.assertEqual(payloads[3 : 3 + len(odd)], [text.encode() for text in odd])
        times = [entry.ns for entry in read_entries(sorted(self.directory.iterdir()))]
        self.assertEqual(times, sorted(times))
        self.assertLess(before, times[0])
        self.assertLess(times[-1], time.time_ns())

    async def test_a_message_with_a_line_break_is_saved_on_one_line(self):
        broken_up = [
            '{"type":\n"heartbeat"}\n',
            update("BTCUSD", 11).replace(", ", ",\r\n"),  # must still count for the seq check
            'not JSON "\\\n\t \u20b9',
        ]

        async def script(client):
            await client.accept(seq=10)
            await client.send(*broken_up, update("BTCUSD", 12))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: update("BTCUSD", 12).encode() in self.written(recorder))
                    self.assertEqual(recorder.connections, 1)
        saved = [p for p in self.payloads() if p.startswith(ESCAPED)]
        self.assertEqual([unescape(p) for p in saved], [text.encode() for text in broken_up])
        warnings = [line for line in logs.output if "contains a line break" in line]
        self.assertEqual(len(warnings), 3)
        self.assertEqual(recorder.gaps, 0)

    async def test_messages_that_waited_while_the_recorder_was_frozen_are_saved(self):
        # Like Ctrl+Z and fg, or a laptop that sleeps: afterwards every timer has run out, but the
        # connection still works and messages are waiting.
        waiting = [update("BTCUSD", seq) for seq in range(11, 311)]

        async def script(client):
            await client.accept(seq=10)
            await asyncio.sleep(0.1)
            await client.send(*waiting)
            time.sleep(FAST.heartbeat_timeout + 1.5)  # blocks the recorder too: same thread
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: waiting[-1].encode() in self.written(recorder))
                    await asyncio.sleep(2 * FAST.heartbeat_timeout)
                    self.assertEqual(recorder.connections, 1)
        self.assertIn("frozen", logs.output[0])
        saved = [p for p in self.payloads() if b'"update"' in p]
        self.assertEqual(saved, [text.encode() for text in waiting])

    async def test_a_freeze_while_waiting_for_a_snapshot_loses_nothing(self):
        waiting = [update("BTCUSD", seq) for seq in range(16, 60)]

        async def script(client):
            await client.accept(seq=10)
            await client.send(update("BTCUSD", 15))  # a gap: the recorder subscribes again
            symbols = await client.expect_subscribe()
            await asyncio.sleep(0.05)
            await client.send(ack(*symbols), snapshot("BTCUSD", 15), *waiting)
            time.sleep(FAST.heartbeat_timeout + 1.5)
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: waiting[-1].encode() in self.written(recorder))
                    self.assertEqual(recorder.connections, 1)
        self.assertEqual(exchange.requests.count(("subscribe", ["BTCUSD"])), 2)

    async def test_a_connection_that_died_while_the_recorder_was_frozen_is_replaced(self):
        async def script(client):
            await client.accept()
            await asyncio.sleep(0.1)
            time.sleep(FAST.heartbeat_timeout + 1.5)
            while True:  # never a heartbeat again
                await client.request()

        async with FakeExchange(script, healthy) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.connections == 2)
        self.assertIn("no heartbeat", logs.output[1])

    async def test_a_disk_error_stops_the_recorder(self):
        # It must not be mistaken for a network error, or the recorder would reconnect for ever
        # while saving nothing.
        async with FakeExchange(healthy) as exchange:
            with self.assertRaises(ExceptionGroup) as caught:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.messages > 2)

                    def fails_once(ns, payload):
                        recorder.writer.write = working
                        raise OSError(28, "No space left on device")

                    working, recorder.writer.write = recorder.writer.write, fails_once
                    await until(lambda: False)
        self.assertIsNotNone(caught.exception.subgroup(OSError))
        self.assertEqual(len(exchange.attempts), 1)

    async def test_statistics_are_printed_and_correct(self):
        async def script(client):
            await client.accept(seq=10)
            await client.send(update("BTCUSD", 15))
            await client.accept(seq=15)
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "INFO") as logs:
                async with self.recording(exchange) as (_, until):
                    await until(lambda: len([line for line in logs.output if "INFO" in line]) >= 3)
        messages = [p for p in self.payloads() if not p.startswith(b"#")]
        total = sum(len(p) for p in messages)
        self.assertRegex(logs.output[1], r"messages=\d+ bytes=\d+ reconnects=0 gaps=1")
        self.assertTrue(
            logs.output[-1].endswith(
                f"final: messages={len(messages)} bytes={total} reconnects=0 gaps=1"
            ),
            logs.output[-1],
        )

    async def test_a_message_larger_than_the_library_default_is_accepted(self):
        async def script(client):
            symbols = await client.expect_subscribe()
            many = [("100.5", "7")] * 200_000  # about 3 MB; the library's limit is 1 MiB
            await client.send(ack(*symbols), snapshot("BTCUSD", 1, asks=many))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            async with self.recording(exchange) as (recorder, until):
                await until(lambda: recorder.bytes > 2_000_000)
                self.assertEqual(recorder.connections, 1)

    async def test_nothing_is_lost_when_the_server_closes_during_a_resubscribe(self):
        # The gap makes the recorder send something while the server has already closed. The
        # messages that arrived before the close must still be written.
        expected = [update("BTCUSD", seq) for seq in range(20, 320)]

        async def script(client):
            await client.accept(seq=10)
            await asyncio.sleep(1.5 * FAST.resubscribe_delay)  # so the repair starts immediately
            client.send_and_close_at_once(*expected)
            await asyncio.sleep(1)

        async with FakeExchange(script, healthy) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.connections == 2)
        saved = [p for p in self.payloads() if b'"update"' in p]
        self.assertEqual(saved, [text.encode() for text in expected])

    # --- staying connected

    async def test_reconnects_when_the_connection_closes(self):
        async with FakeExchange(closes, healthy) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.connections == 2 and recorder.messages > 4)
        self.assertIn("connection closed", logs.output[0])
        markers = [p for p in self.payloads() if p.startswith(b"#")]
        self.assertEqual(markers, [CONNECT, DISCONNECT, CONNECT, DISCONNECT])
        self.assertIn("reconnects=1", recorder.stats())
        subscribes = [symbols for kind, symbols in exchange.requests if kind == "subscribe"]
        self.assertEqual(subscribes, [["BTCUSD"], ["BTCUSD"]])

    async def test_reconnects_when_only_heartbeats_stop(self):
        async def no_heartbeats(client):
            await client.accept(seq=10)
            for seq in range(11, 10_000):  # book data keeps flowing
                await client.send(update("BTCUSD", seq))
                await asyncio.sleep(0.02)

        async with FakeExchange(no_heartbeats, healthy) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.connections == 2)
                    # With heartbeats, the second connection must outlive the timeout.
                    await asyncio.sleep(2 * FAST.heartbeat_timeout)
                    self.assertEqual(recorder.connections, 2)
        self.assertIn("no heartbeat for 0.6 s", logs.output[0])
        waited = exchange.attempts[1] - exchange.attempts[0]
        self.assertGreaterEqual(waited, FAST.heartbeat_timeout)

    async def test_asks_for_heartbeats(self):
        async with FakeExchange(healthy) as exchange:
            async with self.recording(exchange) as (recorder, until):
                await until(lambda: recorder.messages > 2)
        self.assertIn(("enable_heartbeat", []), exchange.requests)

    async def test_http_429_waits_much_longer(self):
        async with FakeExchange(429, healthy) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.connections == 1)
        self.assertIn("HTTP 429; reconnecting in 0.7 s", logs.output[0])
        waited = exchange.attempts[1] - exchange.attempts[0]
        self.assertGreaterEqual(waited, FAST.too_many_requests)
        self.assertEqual(Timing().too_many_requests, 600)

    async def test_can_be_stopped_during_the_long_wait(self):
        timing = dataclasses.replace(FAST, too_many_requests=60)
        async with FakeExchange(429) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                started = time.monotonic()
                async with self.recording(exchange, timing=timing) as (_, until):
                    await until(lambda: logs.output)
        self.assertLess(time.monotonic() - started, 3)

    async def test_keeps_trying_when_the_network_is_down(self):
        exchange = mock.Mock(url="ws://127.0.0.1:1")  # nothing listens there
        with self.assertLogs("record", "WARNING") as logs:
            async with self.recording(exchange) as (_, until):
                await until(lambda: len(logs.output) >= 3)
        self.assertIn("cannot connect", logs.output[0])

    async def test_other_http_errors_use_the_normal_backoff(self):
        async with FakeExchange(503, 503, healthy) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.connections == 1)
        self.assertLess(exchange.attempts[2] - exchange.attempts[0], FAST.too_many_requests)

    async def test_connection_attempts_are_spaced_out(self):
        async def closes_at_once(client):
            pass

        starts = []  # measured here and not in the server, which may see an attempt a bit later

        def connect(*args, **kwargs):
            starts.append(time.monotonic())
            return real_connect(*args, **kwargs)

        real_connect = record.connect
        timing = dataclasses.replace(FAST, connect_spacing=0.1, first_retry=0.001, longest_retry=0.001)
        async with FakeExchange(closes_at_once) as exchange:
            with self.assertLogs("record", "WARNING"), mock.patch.object(record, "connect", connect):
                async with self.recording(exchange, timing=timing) as (_, until):
                    await until(lambda: len(starts) == 6)
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        self.assertGreater(min(gaps), 0.095)
        # The real setting must stay below Delta's limit of 150 connections per 5 minutes.
        self.assertLess(300 / Timing().connect_spacing, 150)

    def test_backoff_doubles_up_to_a_limit(self):
        recorder = Recorder(["BTCUSD"], self.directory)
        for failures, longest in [(1, 1), (2, 2), (5, 16), (7, 60), (5000, 60)]:
            delays = [recorder._backoff(failures) for _ in range(200)]
            self.assertLessEqual(max(delays), longest)
            self.assertGreaterEqual(min(delays), longest / 2)
            self.assertGreater(len(set(delays)), 100, "no jitter")

    async def test_backoff_counts_failures_and_restarts_after_a_healthy_connection(self):
        async def lasts(client):
            await client.accept()
            await asyncio.sleep(0.4)

        timing = dataclasses.replace(FAST, healthy_after=0.3)
        with mock.patch.object(Recorder, "_backoff", return_value=0.01) as backoff:
            async with FakeExchange(503, 503, lasts, 503) as exchange:
                with self.assertLogs("record", "WARNING"):
                    async with self.recording(exchange, timing=timing) as (_, until):
                        await until(lambda: backoff.call_count >= 5)
        self.assertEqual([call.args[0] for call in backoff.call_args_list[:5]], [1, 2, 1, 2, 3])

    def test_the_real_waiting_times(self):
        t = Timing()
        self.assertEqual((t.heartbeat_timeout, t.snapshot_timeout, t.stats_every), (35, 30, 60))
        self.assertEqual((t.ack_timeout, t.resubscribe_delay), (10, 5))
        self.assertEqual((t.quiet_after, t.longest_quiet), (60, 3600))
        self.assertLessEqual(t.sync_every, 5)

    # --- gaps and server errors

    async def test_a_gap_is_recorded_and_repaired_with_a_new_snapshot(self):
        async def script(client):
            await client.accept(seq=10)
            await client.send(update("BTCUSD", 11), update("BTCUSD", 14))  # 12 and 13 are missing
            await client.accept(seq=500)  # a snapshot may have any seq
            await client.send(update("BTCUSD", 501))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: update("BTCUSD", 501).encode() in self.written(recorder))
        self.assertEqual(len(logs.output), 1)
        self.assertIn("seq gap on BTCUSD: expected 12, got 14", logs.output[0])
        self.assertEqual(recorder.gaps, 1)
        self.assertEqual(recorder.connections, 1)
        payloads = self.payloads()
        # The message after the gap is kept, and the marker follows it.
        place = payloads.index(update("BTCUSD", 14).encode())
        self.assertEqual(payloads[place + 1], b"#GAP BTCUSD 12 14")
        # Subscribing twice gives no new snapshot on the real server, so unsubscribe comes first.
        self.assertEqual(
            exchange.requests[1:],
            [("subscribe", ["BTCUSD"]), ("unsubscribe", ["BTCUSD"]), ("subscribe", ["BTCUSD"])],
        )

    async def test_one_lost_message_is_a_gap(self):
        async def script(client):
            await client.accept(seq=10)
            await client.send(update("BTCUSD", 12))
            await client.request()  # the unsubscribe; the real server answers it like this:
            await client.send(ack("BTCUSD").replace("subscriptions", "unsubscribed"))
            await client.accept(seq=12)
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: snapshot("BTCUSD", 12).encode() in self.written(recorder))
        self.assertEqual(recorder.gaps, 1)
        self.assertEqual(len(logs.output), 1, "the reply to our unsubscribe is nothing unusual")

    async def test_an_infinite_seq_does_not_stop_the_recorder(self):
        # Python reads the JSON number 1e999 as infinity, which cannot be written as an integer.
        infinite = update("BTCUSD", 11).replace('"seq": 11', '"seq": 1e999')

        async def script(client):
            await client.accept(seq=10)
            await client.send(infinite, update("BTCUSD", 12))
            await client.accept(seq=12)  # the unreadable message is a gap, repaired as usual
            await client.send(update("BTCUSD", 13))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: update("BTCUSD", 13).encode() in self.written(recorder))
        self.assertIn(infinite.encode(), self.payloads())
        self.assertIn(b"#GAP BTCUSD 11 12", self.payloads())
        self.assertEqual((recorder.gaps, recorder.connections), (1, 1))
        self.assertIn("seq is not a whole number", logs.output[0])

    async def test_an_update_before_the_first_snapshot_is_not_a_gap(self):
        async def script(client):
            symbols = await client.expect_subscribe()
            await client.send(ack(*symbols), update("BTCUSD", 50), snapshot("BTCUSD", 50))
            await client.stay_alive()

        async with FakeExchange(closes, script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: snapshot("BTCUSD", 50).encode() in self.written(recorder))
        self.assertEqual(recorder.gaps, 0)

    def written(self, recorder) -> list[bytes]:
        """What is in the open file so far."""
        recorder.writer.sync()
        return [entry.payload for entry in read_entries(sorted(self.directory.glob("*.tsv")))]

    async def test_seq_is_tracked_per_symbol(self):
        async def script(client):
            await client.expect_subscribe()
            await client.send(ack("BTCUSD", "ETHUSD"), snapshot("BTCUSD", 10), snapshot("ETHUSD", 900))
            await client.send(update("BTCUSD", 11), update("ETHUSD", 901), update("BTCUSD", 12))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            async with self.recording(exchange, ["BTCUSD", "ETHUSD"]) as (recorder, until):
                await until(lambda: recorder.messages > 6)
        self.assertEqual(recorder.gaps, 0)

    async def test_a_repeated_message_counts_as_a_gap(self):
        async def script(client):
            await client.accept(seq=10)
            await client.send(update("BTCUSD", 11), update("BTCUSD", 11))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.gaps == 1)
        self.assertIn(b"#GAP BTCUSD 12 11", self.payloads())

    async def test_many_gaps_do_not_cause_a_flood_of_requests(self):
        async def script(client):
            async def read_requests():
                while True:
                    await client.request()

            await client.accept(seq=10)
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(read_requests())
                # Every update has a gap before it. They go on long after the resubscribe.
                for seq in range(20, 2000, 10):
                    await client.send(update("BTCUSD", seq))
                    await asyncio.sleep(0.001)
                await client.send(ack("BTCUSD"), snapshot("BTCUSD", 5000))
                await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: snapshot("BTCUSD", 5000).encode() in self.written(recorder))
        self.assertEqual(recorder.gaps, 198)
        self.assertEqual([kind for kind, _ in exchange.requests].count("unsubscribe"), 1)

    async def test_repairs_of_one_symbol_are_spaced_out(self):
        times = []

        async def script(client):
            for _ in range(4):
                await client.accept(seq=10)
                times.append(time.monotonic())
                await client.send(update("BTCUSD", 15))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (_, until):
                    await until(lambda: len(times) == 4)
        self.assertGreater(times[3] - times[0], 2.8 * FAST.resubscribe_delay)

    async def test_a_broken_symbol_does_not_disconnect_the_others(self):
        async def script(client):
            await client.expect_subscribe()
            await client.send(ack("BTCUSD", "ETHUSD"), snapshot("BTCUSD", 1), server_error("ETHUSD"))

            async def ignore_requests():
                while True:
                    kind, symbols = await client.request()
                    if kind == "subscribe":
                        await client.send(ack(*symbols))

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(ignore_requests())
                tasks.create_task(client.stay_alive())

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange, ["BTCUSD", "ETHUSD"]) as (recorder, until):
                    await until(lambda: exchange.requests.count(("subscribe", ["ETHUSD"])) == 3)
                    self.assertEqual(recorder.connections, 1)
        self.assertNotIn(("unsubscribe", ["BTCUSD"]), exchange.requests)

    async def test_no_snapshot_after_a_resubscribe_means_reconnect(self):
        async def ignores_resubscribe(client):
            await client.accept(seq=10)
            await client.send(update("BTCUSD", 15))
            symbols = await client.expect_subscribe()
            await client.send(ack(*symbols))
            await client.stay_alive()

        async with FakeExchange(ignores_resubscribe, healthy) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.connections == 2)
        self.assertIn("no snapshot for BTCUSD within 0.4 s", logs.output[1])
        self.assertIn("no symbol has a snapshot; reconnecting", logs.output[2])

    async def test_a_server_error_resubscribes_only_that_symbol_after_a_delay(self):
        times = {}

        async def script(client):
            loop = asyncio.get_running_loop()
            await client.expect_subscribe()
            await client.send(ack("BTCUSD", "ETHUSD"), snapshot("BTCUSD", 10), server_error("ETHUSD"))
            times["error"] = loop.time()
            await client.accept(seq=900)
            times["resubscribed"] = loop.time()
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "ERROR") as logs:
                async with self.recording(exchange, ["BTCUSD", "ETHUSD"]) as (recorder, until):
                    await until(lambda: "resubscribed" in times and "SNAPSHOT" not in recorder.stats())
        self.assertIn("server error for ETHUSD: made-up failure", logs.output[0])
        self.assertEqual(exchange.requests[-1], ("subscribe", ["ETHUSD"]))
        self.assertGreater(times["resubscribed"] - times["error"], 0.9 * FAST.resubscribe_delay)
        self.assertEqual(recorder.connections, 1)

    # --- "type":"subscriptions" does not mean success

    async def assert_startup_fails(self, reply: list[str], expected: str):
        async def script(client):
            await client.expect_subscribe()
            await client.send(*reply)
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertRaises(ExceptionGroup) as caught:
                async with self.recording(exchange, ["BTCUSD", "ETHUSD"]) as (_, until):
                    await until(lambda: False)
        (problem,) = caught.exception.exceptions
        self.assertIsInstance(problem, SubscriptionProblem)
        self.assertIn(expected, str(problem))
        self.assertEqual(len(exchange.attempts), 1, "it must not retry at startup")
        self.assertIn(reply[0].encode(), self.payloads(), "the reply itself must be recorded")

    async def test_full_success(self):
        async with FakeExchange(healthy) as exchange:
            async with self.recording(exchange, ["BTCUSD", "ETHUSD"]) as (recorder, until):
                await until(lambda: recorder.messages > 3)
                await asyncio.sleep(1.5 * FAST.ack_timeout)
                self.assertEqual(recorder.connections, 1)
                self.assertNotIn("SNAPSHOT", recorder.stats())

    async def test_full_rejection_stops_at_startup(self):
        await self.assert_startup_fails([rejection("no such channel")], "ob_updates: no such channel")

    async def test_mixed_reply_stops_at_startup(self):
        mixed = (
            '{"channels":[{"name":"ob_updates","symbols":["BTCUSD","ETHUSD"]},'
            '{"error":"made-up reason","name":"ob_updates"}],"type":"subscriptions"}'
        )
        await self.assert_startup_fails([mixed], "ob_updates: made-up reason")

    async def test_missing_symbol_stops_at_startup(self):
        await self.assert_startup_fails([ack("BTCUSD")], "no acknowledgement for ETHUSD within 0.4 s")

    async def test_ack_split_over_two_messages_is_fine(self):
        async def script(client):
            await client.expect_subscribe()
            await client.send(ack("BTCUSD"), ack("ETHUSD"))
            await client.send(snapshot("BTCUSD", 1), snapshot("ETHUSD", 1))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            async with self.recording(exchange, ["BTCUSD", "ETHUSD"]) as (recorder, until):
                await until(lambda: recorder.messages > 4)
                await asyncio.sleep(1.5 * FAST.ack_timeout)
                self.assertEqual(recorder.connections, 1)

    async def assert_healthy_symbol_survives(self, reply: list[str], expected: str):
        """After a reconnect, ETHUSD fails twice and then works. BTCUSD must not notice."""

        async def script(client):
            await client.expect_subscribe()
            await client.send(*reply, snapshot("BTCUSD", 1))

            async def answer_retries():
                await client.expect_subscribe()
                await client.send(*reply)
                await client.accept(seq=900)

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(answer_retries())
                tasks.create_task(client.stay_alive())

        async with FakeExchange(closes, script) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange, ["BTCUSD", "ETHUSD"]) as (recorder, until):
                    await until(lambda: snapshot("ETHUSD", 900).encode() in self.written(recorder))
                    self.assertEqual(recorder.connections, 2)
        failures = [line for line in logs.output if "SUBSCRIPTION FAILED for ETHUSD" in line]
        self.assertEqual(len(failures), 2)
        self.assertIn(expected, failures[0])
        self.assertIn("asking again in 0.1 s", failures[0])
        self.assertIn("asking again in 0.2 s", failures[1])  # backoff
        self.assertNotIn(("unsubscribe", ["BTCUSD"]), exchange.requests)

    async def test_an_unacknowledged_symbol_does_not_stop_the_others(self):
        await self.assert_healthy_symbol_survives(
            [ack("BTCUSD")], "no acknowledgement for ETHUSD within 0.4 s"
        )

    async def test_a_rejected_symbol_does_not_stop_the_others(self):
        # The rejection comes before the snapshot of the healthy symbol.
        await self.assert_healthy_symbol_survives(
            [ack("BTCUSD"), rejection("delisted")], "rejected by the server: ob_updates: delisted"
        )

    async def test_a_rejection_of_the_whole_request_is_retried_symbol_by_symbol(self):
        # One bad symbol may get the request for all symbols rejected.
        async def script(client):
            async def answer():
                while True:
                    symbols = await client.expect_subscribe()
                    if "ETHUSD" in symbols:
                        await client.send(rejection("delisted"))
                    else:
                        await client.send(ack(*symbols), snapshot("BTCUSD", 7))

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(answer())
                tasks.create_task(client.stay_alive())

        async with FakeExchange(closes, script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange, ["ETHUSD", "BTCUSD"]) as (recorder, until):
                    await until(lambda: snapshot("BTCUSD", 7).encode() in self.written(recorder))
                    await asyncio.sleep(0.5)
                    self.assertEqual(recorder.connections, 2)
        self.assertGreater(exchange.requests.count(("subscribe", ["ETHUSD"])), 1)
        self.assertEqual(exchange.requests.count(("subscribe", ["BTCUSD"])), 1)

    async def test_repeated_server_errors_do_not_postpone_the_repair(self):
        async def script(client):
            await client.accept(seq=1)

            async def errors():
                while True:
                    await client.send(server_error("BTCUSD"), HEARTBEAT)
                    await asyncio.sleep(0.02)

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(errors())
                await client.expect_subscribe()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING"):
                async with self.recording(exchange) as (_, until):
                    await until(lambda: ("unsubscribe", ["BTCUSD"]) in exchange.requests)
                    waited = asyncio.get_running_loop().time() - exchange.attempts[0]
        self.assertLess(waited, 5 * FAST.resubscribe_delay)

    async def test_backoff_of_a_symbol_is_limited_and_restarts_after_a_snapshot(self):
        recorder = Recorder(["ETHUSD"], self.directory)
        sub = recorder._subscriptions["ETHUSD"] = Subscription()
        delays = []
        with self.assertLogs("record", "ERROR"):
            for _ in range(6):
                recorder._retry_symbol("ETHUSD", "made-up", 1000)
                delays.append(sub.resubscribe_at - 1000)
            self.assertEqual(delays, [5, 10, 20, 40, 60, 60])
            recorder._on_book({"action": "snapshot", "sy": "ETHUSD", "seq": 1})
            self.assertIsNone(sub.resubscribe_at)
            recorder._retry_symbol("ETHUSD", "made-up", 1000)
        self.assertEqual(sub.resubscribe_at, 1005)

    # --- a symbol without updates

    async def test_a_quiet_symbol_is_resubscribed_less_and_less_often(self):
        times = []

        async def script(client):
            await client.expect_subscribe()
            await client.send(ack("BTCUSD", "ETHUSD"), snapshot("BTCUSD", 1), snapshot("ETHUSD", 5))
            times.append(time.monotonic())

            async def answer_quiet_symbol():
                for _ in range(3):
                    await client.accept(seq=5)
                    times.append(time.monotonic())

            async def busy_symbol():
                for seq in range(2, 100_000):
                    await client.send(update("BTCUSD", seq), HEARTBEAT)
                    await asyncio.sleep(0.02)

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(answer_quiet_symbol())
                tasks.create_task(busy_symbol())

        timing = dataclasses.replace(FAST, quiet_after=0.3, longest_quiet=0.6)
        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange, ["BTCUSD", "ETHUSD"], timing) as (recorder, until):
                    await until(lambda: len(times) == 4)
                    self.assertEqual(recorder.connections, 1)
        waits = [b - a for a, b in zip(times, times[1:])]
        for wait, expected in zip(waits, [0.3, 0.6, 0.6]):
            self.assertGreater(wait, expected - 0.02)
            self.assertLess(wait, expected + 0.25)
        self.assertIn("no update for ETHUSD for 0.3 s", logs.output[0])
        self.assertEqual(len(logs.output), 3)
        self.assertNotIn(("unsubscribe", ["BTCUSD"]), exchange.requests)

    async def test_quiet_limit_restarts_only_after_a_busy_time(self):
        recorder = Recorder(["ETHUSD"], self.directory)
        sub = recorder._subscriptions["ETHUSD"] = Subscription(quiet_limit=240, has_snapshot=True)
        with mock.patch.object(record.time, "monotonic") as clock:

            def updates(start, stop, step):
                for now in range(start, stop, step):
                    clock.return_value = now
                    seq = (sub.last_seq or 0) + 1
                    recorder._on_book({"action": "update", "sy": "ETHUSD", "seq": seq})

            updates(1000, 5000, 90)  # always just over a minute apart: this is normal for it
            self.assertEqual(sub.quiet_limit, 240)
            updates(5000, 5200, 1)  # busy, but not yet for long enough
            self.assertEqual(sub.quiet_limit, 240)
            updates(5200, 5400, 1)
            self.assertEqual(sub.quiet_limit, 60)

    async def test_rejection_after_a_reconnect_is_logged_and_retried(self):
        async def rejects(client):
            await client.expect_subscribe()
            await client.send(rejection("down for maintenance"))
            await client.stay_alive()

        async with FakeExchange(closes, rejects, rejects, healthy) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange) as (recorder, until):
                    await until(lambda: recorder.connections == 4 and "SNAPSHOT" not in recorder.stats())
        failures = [line for line in logs.output if "SUBSCRIPTION FAILED" in line]
        self.assertEqual(len(failures), 2)
        self.assertIn("down for maintenance", failures[0])

    async def test_warns_when_a_symbol_gets_no_snapshot(self):
        async def script(client):
            symbols = await client.expect_subscribe()
            await client.send(ack(*symbols), snapshot("BTCUSD", 1))  # and nothing for TYPO
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            with self.assertLogs("record", "WARNING") as logs:
                async with self.recording(exchange, ["BTCUSD", "TYPO"]) as (recorder, until):
                    await until(lambda: logs.output)
                    self.assertIn("NO SNAPSHOT YET: TYPO", recorder.stats())
                    await asyncio.sleep(0.2)
                    self.assertNotIn("BTCUSD", recorder.stats())
        self.assertEqual(len(logs.output), 1)
        self.assertIn("no snapshot for TYPO within 0.4 s", logs.output[0])
        self.assertEqual(recorder.connections, 1)


class WriterTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)

    def test_a_new_file_starts_with_every_utc_hour(self):
        hour = 500_000 * HOUR_NS
        writer = CaptureWriter(self.directory)
        writer.write(hour + 1000, b"first")
        writer.write(hour + HOUR_NS - 1, b"last of the hour")
        writer.write(hour + HOUR_NS, b"next hour")
        writer.write(hour + HOUR_NS - 5, b"clock set back a little")
        writer.close()
        writer.wait_for_compression()
        names = sorted(path.name for path in self.directory.iterdir())
        self.assertEqual(
            names,
            ["ob_updates_20270115T080000.000001Z.tsv.gz", "ob_updates_20270115T090000.000000Z.tsv.gz"],
        )
        contents = [gzip.decompress((self.directory / name).read_bytes()) for name in names]
        self.assertEqual(
            contents,
            [
                b"%d\tfirst\n%d\tlast of the hour\n" % (hour + 1000, hour + HOUR_NS - 1),
                b"%d\tnext hour\n%d\tclock set back a little\n" % (hour + HOUR_NS, hour + HOUR_NS - 5),
            ],
        )

    def test_a_restart_never_touches_an_old_file(self):
        ns = 500_000 * HOUR_NS
        for text in (b"one", b"two", b"three"):  # three runs that start at the same moment
            writer = CaptureWriter(self.directory)
            writer.write(ns, text)
            if text != b"two":  # the second run crashes: its file is never compressed
                writer.close()
                writer.wait_for_compression()
            else:
                writer.sync()
                writer._file.close()
        paths = sorted(self.directory.iterdir())
        self.assertEqual(len(paths), 3)
        self.assertEqual([entry.payload for entry in read_entries(paths)], [b"one", b"two", b"three"])

    def test_sync_forces_the_data_onto_the_disk(self):
        writer = CaptureWriter(self.directory)
        writer.write(500_000 * HOUR_NS, b"x")
        with mock.patch.object(record.os, "fsync") as fsync:
            writer.sync()
        fsync.assert_called_once_with(writer._file.fileno())
        self.assertIn(b"x", Path(writer._file.name).read_bytes())
        writer._file.close()

    def test_file_names_use_utc_in_any_time_zone(self):
        self.addCleanup(time.tzset)  # runs after the patch below has restored TZ
        with mock.patch.dict("os.environ", TZ="Asia/Kolkata"):
            time.tzset()
            writer = CaptureWriter(self.directory)
            writer.write(500_000 * HOUR_NS, b"x")
        writer._file.close()
        (path,) = self.directory.iterdir()
        self.assertEqual(path.name, "ob_updates_20270115T080000.000000Z.tsv")

    def test_recording_goes_on_if_gzip_cannot_be_started(self):
        writer = CaptureWriter(self.directory)
        writer.write(500_000 * HOUR_NS, b"first hour")
        with mock.patch.object(record.subprocess, "Popen", side_effect=OSError("no gzip")):
            with self.assertLogs("record", "ERROR") as logs:
                writer.write(500_001 * HOUR_NS, b"second hour")
        self.assertIn("cannot start gzip", logs.output[0])
        writer.sync()
        paths = sorted(self.directory.iterdir())
        self.assertEqual([entry.payload for entry in read_entries(paths)], [b"first hour", b"second hour"])
        writer._file.close()

    def test_a_failed_compression_is_reported_and_keeps_the_file(self):
        writer = CaptureWriter(self.directory)
        writer.write(500_000 * HOUR_NS, b"precious")
        path = Path(writer._file.name)
        path.with_name(path.name + ".gz").write_bytes(b"in the way")  # gzip refuses to overwrite it
        writer.close()
        with self.assertLogs("record", "ERROR") as logs:
            writer.wait_for_compression()
        self.assertIn("gzip failed", logs.output[0])
        self.assertIn(b"precious", path.read_bytes())


class SignalTest(unittest.IsolatedAsyncioTestCase):
    """Runs the real script as its own process and stops it from outside."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)

    async def start(self, exchange, *symbols, before_start=None):
        return await asyncio.create_subprocess_exec(
            sys.executable, SCRIPTS / "record.py", "--url", exchange.url, "--out", self.directory,
            *symbols, stderr=asyncio.subprocess.PIPE, preexec_fn=before_start,
        )  # fmt: skip

    async def until_receiving(self, exchange):
        async with asyncio.timeout(20):
            while "subscribe" not in [kind for kind, _ in exchange.requests]:
                await asyncio.sleep(0.02)
        await asyncio.sleep(0.3)

    async def assert_stops_cleanly(self, *signals, before_start=None):
        async with FakeExchange(healthy) as exchange:
            process = await self.start(exchange, before_start=before_start)
            await self.until_receiving(exchange)
            for signum in signals:
                process.send_signal(signum)
            _, log = await asyncio.wait_for(process.communicate(), 10)
        self.assertEqual(process.returncode, 0, log.decode())
        self.assertIn(("subscribe", ["BTCUSD", "ETHUSD"]), exchange.requests)  # the default
        (path,) = self.directory.iterdir()
        self.assertEqual(path.suffix, ".gz")
        payloads = [entry.payload for entry in read_entries([path])]
        self.assertEqual((payloads[0], payloads[-1]), (CONNECT, DISCONNECT))
        self.assertIn(HEARTBEAT.encode(), payloads)
        self.assertNotIn(b"Traceback", log)

    async def test_ctrl_c(self):
        await self.assert_stops_cleanly(signal.SIGINT)

    async def test_second_ctrl_c_while_stopping(self):
        # `timeout` also passes Ctrl+C on, so the recorder gets it twice even from one key press.
        with tempfile.TemporaryDirectory() as folder:
            slow_gzip = Path(folder) / "gzip"
            slow_gzip.write_text('#!/bin/sh\nsleep 0.6\nexec /usr/bin/gzip "$@"\n')
            slow_gzip.chmod(0o755)
            path = f"{folder}:{os.environ['PATH']}"
            async with FakeExchange(healthy) as exchange:
                with mock.patch.dict("os.environ", PATH=path):
                    process = await self.start(exchange)
                await self.until_receiving(exchange)
                process.send_signal(signal.SIGINT)
                await asyncio.sleep(0.3)  # now it waits for the slow compression
                process.send_signal(signal.SIGINT)
                await asyncio.wait_for(process.wait(), 10)
                files = [path.suffix for path in self.directory.iterdir()]
                await process.communicate()
        self.assertEqual((process.returncode, files), (0, [".gz"]))

    async def test_kill(self):
        await self.assert_stops_cleanly(signal.SIGTERM)

    async def test_closed_terminal(self):
        await self.assert_stops_cleanly(signal.SIGHUP)

    async def test_nohup_keeps_recording_when_the_terminal_closes(self):
        def like_nohup():
            signal.signal(signal.SIGHUP, signal.SIG_IGN)

        async with FakeExchange(healthy) as exchange:
            process = await self.start(exchange, before_start=like_nohup)
            await self.until_receiving(exchange)
            process.send_signal(signal.SIGHUP)
            await asyncio.sleep(0.5)
            self.assertIsNone(process.returncode, "it must still be running")
            process.send_signal(signal.SIGTERM)
            await asyncio.wait_for(process.communicate(), 10)
        self.assertEqual(process.returncode, 0)

    async def test_a_second_recorder_in_the_same_folder_exits_with_an_error(self):
        async with FakeExchange(healthy) as exchange:
            first = await self.start(exchange)
            await self.until_receiving(exchange)
            second = await self.start(exchange)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(second.wait(), 5)
            stopped_by_itself = second.returncode
            if stopped_by_itself is None:
                second.kill()
            _, log = await second.communicate()
            files = list(self.directory.iterdir())
            self.assertIsNone(first.returncode, "the first recorder must not be disturbed")
            first.kill()  # even a killed recorder must not leave the folder locked
            await first.communicate()
            third = await self.start(exchange)
            await asyncio.sleep(1)
            self.assertIsNone(third.returncode)
            third.send_signal(signal.SIGINT)
            await third.communicate()
        self.assertEqual(stopped_by_itself, 1)
        self.assertIn(b"another recorder is already writing to", log)
        self.assertNotIn(b"Traceback", log)
        self.assertEqual(len(files), 1)

    async def test_ctrl_c_when_started_in_the_background(self):
        # A shell starts background jobs with SIGINT ignored, and Python then leaves it ignored.
        def like_a_shell():
            signal.signal(signal.SIGINT, signal.SIG_IGN)

        await self.assert_stops_cleanly(signal.SIGINT, before_start=like_a_shell)

    async def test_a_crash_loses_only_the_last_seconds(self):
        async with FakeExchange(healthy) as exchange:
            process = await self.start(exchange)
            await self.until_receiving(exchange)
            await asyncio.sleep(Timing().sync_every + 0.5)
            process.kill()  # SIGKILL: the recorder gets no chance to clean up
            await process.communicate()
        (path,) = self.directory.iterdir()
        self.assertEqual(path.suffix, ".tsv")
        entries = [entry for entry in read_entries([path]) if entry.ns is not None]
        self.assertGreater(entries[-1].ns - entries[0].ns, 1_500_000_000)

    async def test_startup_rejection_exits_non_zero_with_a_clear_error(self):
        async def script(client):
            await client.expect_subscribe()
            await client.send(rejection("made-up reason"))
            await client.stay_alive()

        async with FakeExchange(script) as exchange:
            process = await self.start(exchange, "NOTREAL")
            _, log = await asyncio.wait_for(process.communicate(), 20)
        self.assertEqual(process.returncode, 1)
        self.assertIn(b"SUBSCRIPTION FAILED: rejected by the server: ob_updates: made-up reason", log)
        self.assertNotIn(b"Traceback", log)


if __name__ == "__main__":
    unittest.main()
