"""The capture file format, shared by the scripts that write and read it.

One line per entry, lines end with a single \\n:

    <local time, unix nanoseconds><TAB><raw message, exactly as received>
    <local time, unix nanoseconds><TAB><marker>

Markers are written by the recorder, never sent by the exchange:

    #CONNECT                                    a connection was opened
    #DISCONNECT                                 it ended, for whatever reason
    #GAP <symbol> <expected seq> <received seq> messages are missing before the previous line
    #ESCAPED "<message>"                        a message from the exchange that contains a line
                                                break, written as JSON text; see unescape()

Files with names ending in .gz are compressed. Files sort by name in time order.
"""

import gzip
import json
import zlib
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

CHANNEL = "ob_updates"

CONNECT = b"#CONNECT"
DISCONNECT = b"#DISCONNECT"
GAP = b"#GAP"
ESCAPED = b"#ESCAPED"


class Entry(NamedTuple):
    where: str  # "file:line", for error messages
    ns: int | None  # None: the line is broken, and payload says how or holds the line
    payload: bytes

    @property
    def is_marker(self) -> bool:
        return self.payload.startswith(b"#")


def read_entries(paths: Iterable[Path]) -> Iterator[Entry]:
    """Yields every line of the files, in order. Broken lines are yielded, never skipped."""
    for path in paths:
        opener = gzip.open if path.suffix == ".gz" else open
        number = 0
        try:
            with opener(path, "rb") as file:
                for number, line in enumerate(file, start=1):
                    where = f"{path.name}:{number}"
                    ns, tab, payload = line.removesuffix(b"\n").partition(b"\t")
                    # No newline means the recorder was killed in the middle of this line.
                    if tab and ns.isdigit() and line.endswith(b"\n"):
                        yield Entry(where, int(ns), payload)
                    else:
                        yield Entry(where, None, line)
        except (EOFError, gzip.BadGzipFile, zlib.error) as error:
            yield Entry(f"{path.name}:{number + 1}", None, f"damaged gzip file: {error}".encode())


def escape(raw: bytes) -> bytes:
    """Turns a message with line breaks into one line. unescape() gives back the exact bytes."""
    # surrogateescape: bytes that are not valid UTF-8 survive as well.
    return ESCAPED + b" " + json.dumps(raw.decode("utf-8", "surrogateescape")).encode()


def unescape(payload: bytes) -> bytes:
    text = json.loads(payload.removeprefix(ESCAPED))
    return text.encode("utf-8", "surrogateescape")


def checksum(asks: list, bids: list) -> int:
    """Delta's `cs`: the CRC32 of the 10 best levels per side.

    Levels are [price text, size text] pairs, best price first. The text must be exactly what the
    exchange sent: "16919.0" and "16919" are the same price but give different checksums.
    """

    def side(levels: list) -> str:
        return ",".join(f"{price}:{size}" for price, size in levels[:10])

    return zlib.crc32(f"{side(asks)}|{side(bids)}".encode())
