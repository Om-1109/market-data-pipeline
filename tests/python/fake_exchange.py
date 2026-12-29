"""A stand-in for Delta's websocket server, plus made-up messages. Used by the tests; no internet."""

import asyncio
import json
import sys
from pathlib import Path

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from capture import CHANNEL, checksum  # noqa: E402  (needs the path above)

HEARTBEAT = '{"ts_origin":1700000000000000,"ts_publish":1700000000000001,"type":"heartbeat"}'


def ack(*symbols: str) -> str:
    return json.dumps(
        {"channels": [{"name": CHANNEL, "symbols": list(symbols)}], "type": "subscriptions"}
    )


def rejection(reason: str = "subscription forbidden on this invalid channel") -> str:
    return json.dumps({"channels": [{"error": reason, "name": CHANNEL}], "type": "subscriptions"})


def snapshot(symbol: str, seq: int, asks=(("100.5", "7"),), bids=(("100.0", "3"),)) -> str:
    asks, bids = [list(level) for level in asks], [list(level) for level in bids]
    message = {"a": asks, "action": "snapshot", "b": bids, "cs": checksum(asks, bids)}
    return json.dumps(message | {"seq": seq, "sy": symbol, "ts": 1700000000000000, "type": CHANNEL})


def update(symbol: str, seq: int, asks=(("100.5", "8"),), bids=()) -> str:
    message = {"a": [list(a) for a in asks], "action": "update", "b": [list(b) for b in bids]}
    # The recorder does not look at an update's checksum, so any number will do.
    message |= {"cs": 1, "seq": seq, "sy": symbol, "ts": 1700000000000000, "type": CHANNEL}
    return json.dumps(message)


def server_error(symbol: str) -> str:
    message = {"action": "error", "msg": "made-up failure", "symbol": symbol, "type": CHANNEL}
    return json.dumps(message)


class Client:
    """The recorder, as the fake exchange sees it."""

    def __init__(self, ws: ServerConnection, requests: list):
        self._ws = ws
        self._requests = requests

    async def send(self, *messages: str) -> None:
        for message in messages:
            await self._ws.send(message)

    def send_and_close_at_once(self, *messages: str) -> None:
        """One write, so the client reads the messages and the close at the same moment."""
        for message in messages:
            self._ws.protocol.send_text(message.encode())
        self._ws.protocol.send_close(1001)
        self._ws.transport.write(b"".join(self._ws.protocol.data_to_send()))

    async def request(self) -> tuple[str, list[str]]:
        """The next request, as (type, symbols)."""
        message = json.loads(await self._ws.recv())
        channels = message.get("payload", {}).get("channels", [])
        found = message["type"], [s for channel in channels for s in channel["symbols"]]
        self._requests.append(found)
        return found

    async def expect_subscribe(self) -> list[str]:
        """Reads requests up to and including the next subscribe. Returns its symbols."""
        while True:
            kind, symbols = await self.request()
            if kind == "subscribe":
                return symbols

    async def accept(self, seq: int = 10) -> None:
        """What the real server does after a good subscribe: an ack, then a snapshot of each."""
        symbols = await self.expect_subscribe()
        await self.send(ack(*symbols), *(snapshot(symbol, seq) for symbol in symbols))

    async def stay_alive(self) -> None:
        """Sends heartbeats until the client leaves."""
        while True:
            await self.send(HEARTBEAT)
            await asyncio.sleep(0.05)


class FakeExchange:
    """Plays one script per connection: the first script for the first connection, and so on.

    A script is an async function that takes a Client. When it returns, the server closes the
    connection. A number in place of a script refuses the connection with that HTTP status.
    The last script is used again for any further connection.
    """

    def __init__(self, *scripts):
        self.scripts = scripts
        self.attempts: list[float] = []  # when each connection was tried, in loop time
        self.requests: list[tuple[str, list[str]]] = []

    async def __aenter__(self):
        self._server = await serve(
            self._play, "127.0.0.1", 0, process_request=self._open, close_timeout=0.2
        )
        self.url = f"ws://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *_):
        self._server.close()
        await self._server.wait_closed()

    def _script(self):
        return self.scripts[min(len(self.attempts), len(self.scripts)) - 1]

    def _open(self, ws: ServerConnection, _request):
        self.attempts.append(asyncio.get_running_loop().time())
        if isinstance(self._script(), int):
            return ws.respond(self._script(), "refused\n")
        return None

    async def _play(self, ws: ServerConnection) -> None:
        try:
            await self._script()(Client(ws, self.requests))
        except ConnectionClosed:
            pass  # the client left first
