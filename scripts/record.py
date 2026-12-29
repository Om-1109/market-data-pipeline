#!/usr/bin/env python3
"""Records Delta Exchange India's public order book feed, one message per line.

    .venv/bin/python scripts/record.py [SYMBOL ...]        default: BTCUSD ETHUSD

Files go to data/raw/, one per UTC hour, and are compressed once closed. Stop with Ctrl+C or
`kill`; closing the terminal also stops it cleanly. scripts/capture.py describes the line format.

Each message is written exactly as received BEFORE it is interpreted, so a surprise in the feed
or a bug in this file cannot lose data.
"""

import argparse
import asyncio
import contextlib
import fcntl
import json
import logging
import os
import random
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from capture import CHANNEL, CONNECT, DISCONNECT, GAP, escape

URL = "wss://public-socket.india.delta.exchange"
RAW_DATA = Path(__file__).resolve().parent.parent / "data" / "raw"
HOUR_NS = 3_600 * 1_000_000_000
# The library refuses messages above 1 MiB by default. A BTCUSD snapshot is about 80 KB, but a
# refused snapshot would mean reconnecting for ever, so leave plenty of room.
MAX_MESSAGE_BYTES = 64 * 1024 * 1024

log = logging.getLogger("record")


@dataclass(frozen=True)
class Timing:
    """Every waiting time, in seconds. Kept together so that tests can shorten them."""

    heartbeat_timeout: float = 35  # the server has gone silent: reconnect
    ack_timeout: float = 10
    snapshot_timeout: float = 30
    resubscribe_delay: float = 5  # after a server error, and between resubscribes of one symbol
    longest_symbol_retry: float = 60  # the delay above doubles up to this while a symbol fails
    quiet_after: float = 60  # no update for one symbol: it may be quiet, or lost. Ask again...
    longest_quiet: float = 3600  # ...but double the wait each time, up to this
    first_retry: float = 1  # doubles with each failed connection...
    longest_retry: float = 60  # ...up to this
    healthy_after: float = 60  # a connection that lasted this long resets the doubling
    connect_spacing: float = 3  # so at most 100 connections per 5 minutes; Delta allows 150
    too_many_requests: float = 600  # after HTTP 429
    sync_every: float = 2  # a crash loses at most this much
    stats_every: float = 60
    close_timeout: float = 2
    frozen_after: float = 1  # a timer that is this late means that the whole program stood still


class StopRequested(Exception):
    """Ctrl+C, kill, or a closed terminal."""


class ConnectionLost(Exception):
    """The connection failed, closed or went silent. The recorder reconnects."""

    def __init__(self, reason: str, retry_after: float | None = None):
        super().__init__(reason)
        self.retry_after = retry_after


class SubscriptionProblem(Exception):
    """A symbol was rejected or not acknowledged at startup. Fatal."""


class CaptureWriter:
    """Appends lines to one file per UTC hour and compresses each file once it is closed."""

    def __init__(self, directory: Path):
        self.directory = directory
        self._file = None
        self._hour = 0
        self._compressing: list[tuple[Path, subprocess.Popen]] = []

    def write(self, ns: int, payload: bytes) -> None:
        hour = ns // HOUR_NS
        # ">" and not "!=": if the clock is set back, stay in the same file instead of starting
        # one that would sort before it.
        if self._file is None or hour > self._hour:
            self.close()
            self._file = self._create(ns)
            self._hour = hour
        self._file.write(b"%d\t%b\n" % (ns, payload))

    def sync(self) -> None:
        """Forces everything written so far onto the disk, and checks on the compressors."""
        if self._file is not None:
            self._file.flush()
            os.fsync(self._file.fileno())
        for path, process in list(self._compressing):
            if process.poll() is not None:
                self._finish(path, process)

    def close(self) -> None:
        if self._file is None:
            return
        self.sync()
        self._file.close()
        path = Path(self._file.name)
        self._file = None
        # A separate process, so receiving never waits for compression. In its own session, so
        # Ctrl+C does not reach it. --synchronous: gzip deletes the original at the end, so its
        # output must really be on the disk by then.
        command = ["gzip", "--synchronous", str(path)]
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as error:  # the data is safe, so this is no reason to stop recording
            log.error("cannot start gzip for %s (%r); the file stays there", path, error)
            return
        self._compressing.append((path, process))

    def wait_for_compression(self) -> None:
        for path, process in list(self._compressing):
            process.wait()
            self._finish(path, process)

    def _finish(self, path: Path, process: subprocess.Popen) -> None:
        self._compressing.remove((path, process))
        if process.returncode != 0:
            log.error("gzip failed on %s (exit %d); the file stays there", path, process.returncode)

    def _create(self, ns: int):
        """Creates a file named after its start time. Never opens or replaces an existing one."""
        self.directory.mkdir(parents=True, exist_ok=True)
        microseconds = ns // 1000
        while True:
            start = time.strftime("%Y%m%dT%H%M%S", time.gmtime(microseconds // 1_000_000))
            path = self.directory / f"{CHANNEL}_{start}.{microseconds % 1_000_000:06}Z.tsv"
            if not path.with_name(path.name + ".gz").exists():
                try:
                    return open(path, "xb")  # x: fail if the file exists
                except FileExistsError:
                    pass
            microseconds += 1


@dataclass
class Subscription:
    """What we know about one symbol on the current connection. Times are time.monotonic()."""

    subscribed_at: float = 0
    failures: int = 0  # in a row, without a snapshot in between
    has_snapshot: bool = False
    last_seq: int | None = None
    ack_due: float | None = None
    snapshot_due: float | None = None
    resubscribe_at: float | None = None
    # For noticing that a symbol went silent while the others go on.
    last_book: float = 0  # last snapshot or update
    last_update: float = 0
    busy_since: float = 0  # since then, updates never stopped for long
    quiet_limit: float = 0

    def quiet_at(self) -> float | None:
        watching = self.has_snapshot and self.resubscribe_at is None
        return self.last_book + self.quiet_limit if watching else None

    def deadlines(self) -> list[float]:
        """When we give up waiting for the exchange."""
        return [t for t in (self.ack_due, self.snapshot_due, self.quiet_at()) if t is not None]

    def timers(self) -> list[float]:
        return self.deadlines() + ([] if self.resubscribe_at is None else [self.resubscribe_at])

    def postpone(self, soon: float) -> None:
        if self.ack_due is not None:
            self.ack_due = max(self.ack_due, soon)
        if self.snapshot_due is not None:
            self.snapshot_due = max(self.snapshot_due, soon)
        self.last_book = max(self.last_book, soon - self.quiet_limit)


def request(kind: str, symbols: list[str]) -> str:
    channels = [{"name": CHANNEL, "symbols": symbols}]
    return json.dumps({"type": kind, "payload": {"channels": channels}})


class Recorder:
    def __init__(
        self, symbols: list[str], directory: Path, url: str = URL, timing: Timing = Timing()
    ):
        self.symbols = symbols
        self.url = url
        self.timing = timing
        self.writer = CaptureWriter(directory)
        self.messages = 0
        self.bytes = 0
        self.connections = 0
        self.gaps = 0
        self._stop = asyncio.Event()
        self._subscribed_once = False
        self._heartbeat_due = 0.0
        self._subscriptions: dict[str, Subscription] = {}

    def stop(self) -> None:
        self._stop.set()

    def stats(self) -> str:
        text = (
            f"messages={self.messages} bytes={self.bytes}"
            f" reconnects={max(0, self.connections - 1)} gaps={self.gaps}"
        )
        waiting = [s for s, sub in self._subscriptions.items() if not sub.has_snapshot]
        return text + (f" NO SNAPSHOT YET: {' '.join(waiting)}" if waiting else "")

    async def run(self) -> None:
        """Records until stop() is called or something fatal happens."""
        try:
            # If one of these tasks fails, the group cancels the others, waits for them to clean
            # up and re-raises. No error can get lost in a background task.
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self._keep_connected())
                tasks.create_task(self._sync_files())
                tasks.create_task(self._print_stats())
                tasks.create_task(self._wait_for_stop())
        except* StopRequested:
            log.info("stopping")
        finally:
            self.writer.close()
            self.writer.wait_for_compression()
            log.info("final: %s", self.stats())

    async def _wait_for_stop(self) -> None:
        await self._stop.wait()
        raise StopRequested

    async def _sync_files(self) -> None:
        while True:
            await asyncio.sleep(self.timing.sync_every)
            self.writer.sync()

    async def _print_stats(self) -> None:
        while True:
            await asyncio.sleep(self.timing.stats_every)
            log.info(self.stats())

    async def _keep_connected(self) -> None:
        failures = 0
        while True:
            started = time.monotonic()
            retry_after = None
            try:
                await self._record_connection()
            except ConnectionLost as lost:
                reason, retry_after = str(lost), lost.retry_after
            lasted = time.monotonic() - started
            failures = 1 if lasted >= self.timing.healthy_after else failures + 1
            delay = self._backoff(failures) if retry_after is None else retry_after
            delay = max(delay, self.timing.connect_spacing - lasted)
            log.warning("%s; reconnecting in %.1f s", reason, delay)
            await asyncio.sleep(delay)

    def _backoff(self, failures: int) -> float:
        # The exponent is capped because 2.0 ** 1024 raises OverflowError.
        delay = min(self.timing.longest_retry, self.timing.first_retry * 2.0 ** min(failures - 1, 30))
        # Jitter: if the exchange restarts, its clients should not all come back at the same moment.
        return delay * random.uniform(0.5, 1.0)

    async def _record_connection(self) -> None:
        """Opens one connection and records it until it ends. Always raises."""
        try:
            # ping_interval=None: Delta's heartbeat is our only test for a dead connection.
            ws = await connect(
                self.url,
                max_size=MAX_MESSAGE_BYTES,
                ping_interval=None,
                close_timeout=self.timing.close_timeout,
            )
        except InvalidStatus as error:
            status = error.response.status_code
            retry_after = self.timing.too_many_requests if status == 429 else None
            raise ConnectionLost(f"server answered HTTP {status}", retry_after) from error
        except (OSError, WebSocketException, ValueError) as error:  # ValueError: a bad redirect
            raise ConnectionLost(f"cannot connect: {error!r}") from error
        # Below, only ConnectionClosed means "network". An OSError would come from writing the
        # file, for example a full disk. It must stop the recorder, not look like a lost connection.
        self.connections += 1
        self._write(CONNECT)
        try:
            await self._receive(ws)
        except ConnectionClosed as closed:
            # If it was a send that failed, messages that came before the close are still waiting.
            with contextlib.suppress(ConnectionClosed):
                while True:
                    self._on_message(await ws.recv(decode=False))
            raise ConnectionLost(f"connection closed: {closed}") from closed
        finally:
            self._write(DISCONNECT)
            self.writer.sync()
            await ws.close()

    async def _receive(self, ws: ClientConnection) -> None:
        self._heartbeat_due = time.monotonic() + self.timing.heartbeat_timeout
        self._subscriptions = {
            symbol: Subscription(quiet_limit=self.timing.quiet_after) for symbol in self.symbols
        }
        await ws.send(json.dumps({"type": "enable_heartbeat"}))
        await self._subscribe(ws, self.symbols)
        while True:
            await self._handle_timers(ws)
            timers = [t for sub in self._subscriptions.values() for t in sub.timers()]
            next_timer = min(timers, default=self._heartbeat_due)
            try:
                async with asyncio.timeout(min(next_timer, self._heartbeat_due) - time.monotonic()):
                    raw = await ws.recv(decode=False)  # False: keep the bytes as they are
            except TimeoutError:
                continue
            self._on_message(raw)

    def _allow_for_a_freeze(self, now: float) -> None:
        """If the program stood still (laptop asleep, Ctrl+Z), messages are waiting unread.

        They may include the heartbeats that we seem to miss, so read them before giving up.
        """
        subscriptions = self._subscriptions.values()
        late = now - min([t for sub in subscriptions for t in sub.deadlines()] + [self._heartbeat_due])
        if late < self.timing.frozen_after:
            return
        log.warning("the recorder was frozen, a timer is %.0f s late; checking the connection", late)
        soon = now + self.timing.resubscribe_delay
        self._heartbeat_due = max(self._heartbeat_due, soon)
        for sub in subscriptions:
            sub.postpone(soon)

    async def _subscribe(self, ws: ClientConnection, symbols: list[str], again=False) -> None:
        if again:
            # The server acknowledges a repeated subscribe but sends no new snapshot, and the
            # snapshot is what we need. Unsubscribing first gets one.
            await ws.send(request("unsubscribe", symbols))
        await ws.send(request("subscribe", symbols))
        now = time.monotonic()
        for sub in [self._subscriptions[symbol] for symbol in symbols]:
            sub.subscribed_at = now
            sub.has_snapshot = False
            sub.resubscribe_at = None
            sub.ack_due = now + self.timing.ack_timeout
            sub.snapshot_due = now + self.timing.snapshot_timeout

    def _retry_symbol(self, symbol: str, problem: str, now: float) -> None:
        """Asks for one symbol again later, and later each time. The others are not disturbed."""
        sub = self._subscriptions[symbol]
        sub.failures += 1
        delay = min(
            self.timing.longest_symbol_retry,
            self.timing.resubscribe_delay * 2.0 ** min(sub.failures - 1, 30),
        )
        sub.ack_due = sub.snapshot_due = None
        sub.resubscribe_at = now + delay
        log.error("%s; asking again in %.1f s", problem, delay)

    def _reconnect_if_nothing_works(self) -> None:
        subscriptions = self._subscriptions.values()
        if not any(sub.has_snapshot or sub.snapshot_due is not None for sub in subscriptions):
            raise ConnectionLost("no symbol has a snapshot")

    async def _handle_timers(self, ws: ClientConnection) -> None:
        now = time.monotonic()
        self._allow_for_a_freeze(now)
        if now >= self._heartbeat_due:
            raise ConnectionLost(f"no heartbeat for {self.timing.heartbeat_timeout:g} s")
        subscriptions = list(self._subscriptions.items())
        missing = [s for s, sub in subscriptions if sub.ack_due is not None and now >= sub.ack_due]
        if missing:
            waited = f"within {self.timing.ack_timeout:g} s"
            self._subscription_failed(
                missing, f"no acknowledgement for {', '.join(missing)} {waited}", now
            )
        for symbol, sub in subscriptions:
            if sub.snapshot_due is not None and now >= sub.snapshot_due:
                # Seen live: a symbol that does not exist is acknowledged like a real one.
                problem = (
                    f"no snapshot for {symbol} within {self.timing.snapshot_timeout:g} s"
                    " (Delta accepts names that do not exist, so check it)"
                )
                self._retry_symbol(symbol, problem, now)
                self._reconnect_if_nothing_works()
            quiet_at = sub.quiet_at()
            if quiet_at is not None and now >= quiet_at:
                log.warning(
                    "no update for %s for %g s; asking for a new snapshot", symbol, sub.quiet_limit
                )
                # It may simply be quiet, so wait longer the next time.
                sub.quiet_limit = min(2 * sub.quiet_limit, self.timing.longest_quiet)
                sub.resubscribe_at = now
            if sub.resubscribe_at is not None and now >= sub.resubscribe_at:
                await self._subscribe(ws, [symbol], again=True)

    def _write(self, payload: bytes) -> None:
        self.writer.write(time.time_ns(), payload)

    def _on_message(self, raw: bytes) -> None:
        if b"\n" in raw:  # as it is, it would become two broken lines
            log.warning("a message contains a line break; saved as #ESCAPED: %r", raw[:200])
            self._write(escape(raw))
        else:
            self._write(raw)
        self.messages += 1
        self.bytes += len(raw)
        try:
            message = json.loads(raw)
            kind = message["type"]
            if kind == "heartbeat":
                self._heartbeat_due = time.monotonic() + self.timing.heartbeat_timeout
            elif kind == "subscriptions":
                self._on_ack(message)
            elif kind == CHANNEL:
                self._on_book(message)
            elif kind != "unsubscribed":
                log.warning("recorded a message of unknown type: %r", raw[:200])
        except (ValueError, LookupError, TypeError, AttributeError, RecursionError) as error:
            log.warning("recorded a message that I cannot interpret (%r): %r", error, raw[:200])

    def _on_ack(self, message: dict) -> None:
        """"type":"subscriptions" alone does not mean success: every channel can hold an error."""
        rejected = []
        for channel in message["channels"]:
            if "error" in channel:
                rejected.append(f"{channel.get('name')}: {channel['error']}")
            elif channel["name"] == CHANNEL:
                for symbol in channel["symbols"]:
                    if symbol in self._subscriptions:
                        self._subscriptions[symbol].ack_due = None
        if rejected:
            # A rejection does not name its symbols: they are the ones still waiting for an answer.
            waiting = [s for s, sub in self._subscriptions.items() if sub.ack_due is not None]
            reason = "rejected by the server: " + "; ".join(rejected)
            self._subscription_failed(waiting, reason, time.monotonic())
        # A symbol missing from the reply keeps its ack_due timer, which then reports it.
        if all(sub.ack_due is None for sub in self._subscriptions.values()):
            self._subscribed_once = True

    def _subscription_failed(self, symbols: list[str], reason: str, now: float) -> None:
        if not self._subscribed_once:  # a mistake at startup should be fixed now
            raise SubscriptionProblem(reason)
        # Later it is probably a problem at the exchange. Stopping would end a long recording.
        if not symbols:
            log.error("SUBSCRIPTION FAILED: %s", reason)
        for symbol in symbols:
            self._retry_symbol(symbol, f"SUBSCRIPTION FAILED for {symbol}: {reason}", now)
        # One bad symbol can fail a request for several. A new connection would send the same
        # request again, so first let each symbol be asked for alone.
        if len(symbols) == 1:
            self._reconnect_if_nothing_works()

    def _on_book(self, message: dict) -> None:
        now = time.monotonic()
        if message["action"] == "error":
            symbol = message["symbol"]
            problem = f"server error for {symbol}: {message.get('msg')}"
            if self._subscriptions[symbol].resubscribe_at is None:
                self._retry_symbol(symbol, problem, now)
            else:  # already planned; repeated errors must not push it further away
                log.error("%s", problem)
            return
        symbol, seq = message["sy"], message["seq"]
        if not isinstance(seq, int):  # for example 1e999, which Python reads as infinity
            raise TypeError(f"seq is not a whole number: {seq!r}")
        sub = self._subscriptions[symbol]
        if message["action"] == "snapshot":
            sub.has_snapshot = True
            sub.snapshot_due = sub.resubscribe_at = None
            sub.failures = 0
        else:
            self._note_update(sub, now)
        sub.last_book = now
        if message["action"] != "snapshot" and sub.last_seq not in (None, seq - 1):
            self.gaps += 1
            self._write(b"%b %b %d %d" % (GAP, symbol.encode(), sub.last_seq + 1, seq))
            log.warning("seq gap on %s: expected %d, got %d", symbol, sub.last_seq + 1, seq)
            # After a gap the book is wrong until the next snapshot, so ask for one. If we are
            # already waiting for one, there is nothing more to do.
            if sub.has_snapshot and sub.resubscribe_at is None:
                sub.resubscribe_at = max(now, sub.subscribed_at + self.timing.resubscribe_delay)
        sub.last_seq = seq

    def _note_update(self, sub: Subscription, now: float) -> None:
        """Shortens the quiet limit again once a symbol has been busy for as long as the limit.

        Not at the first update: a symbol with an update every 90 seconds would then give a
        warning every 90 seconds.
        """
        if now - sub.last_update >= self.timing.quiet_after:
            sub.busy_since = now
        sub.last_update = now
        if now - sub.busy_since >= sub.quiet_limit:
            sub.quiet_limit = self.timing.quiet_after


def symbol_name(text: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", text):
        raise argparse.ArgumentTypeError(f"not a symbol: {text!r}")
    return text


def lock(directory: Path) -> int | None:
    """Reserves the folder for this process. None: another recorder is using it.

    Two recorders in one folder would mix their files. The lock is on the folder itself, so there
    is no lock file to clean up, and the system releases it however this process ends.
    """
    directory.mkdir(parents=True, exist_ok=True)
    folder = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(folder)
        return None
    return folder


def main() -> int:
    parser = argparse.ArgumentParser(description="Record Delta Exchange India's order book feed.")
    parser.add_argument("symbols", nargs="*", type=symbol_name, default=["BTCUSD", "ETHUSD"])
    parser.add_argument("--out", type=Path, default=RAW_DATA, help="default: %(default)s")
    parser.add_argument("--url", default=URL, help=argparse.SUPPRESS)  # for the tests
    args = parser.parse_args()

    logging.Formatter.converter = time.gmtime
    logging.basicConfig(format="%(asctime)sZ %(levelname)s %(message)s", level=logging.INFO)
    logging.getLogger("websockets").setLevel(logging.WARNING)

    if lock(args.out) is None:  # otherwise the lock is held until this process ends
        log.error("another recorder is already writing to %s; stop it or use --out", args.out)
        return 1

    recorder = Recorder(list(dict.fromkeys(args.symbols)), args.out, args.url)
    exit_code = 0
    stop_signals = [signal.SIGINT, signal.SIGTERM]
    # SIGHUP means that the terminal was closed. nohup starts us with it ignored: respect that.
    if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
        stop_signals.append(signal.SIGHUP)

    async def record() -> None:
        # Our own handlers, because a job started in the background begins with SIGINT ignored.
        for signum in stop_signals:
            asyncio.get_running_loop().add_signal_handler(signum, recorder.stop)
        log.info("recording %s to %s", " ".join(recorder.symbols), args.out)
        try:
            await recorder.run()
        finally:
            # A second Ctrl+C must not kill Python in its last moments and spoil the exit code.
            for signum in stop_signals:
                asyncio.get_running_loop().remove_signal_handler(signum)
                signal.signal(signum, signal.SIG_IGN)

    try:
        asyncio.run(record())
    except* SubscriptionProblem as group:
        for problem in group.exceptions:
            log.error("SUBSCRIPTION FAILED: %s", problem)
        exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
