# Feed protocol: Delta Exchange India, `ob_updates`

Source: <https://docs.delta.exchange/>, section `ob_updates`. If real data
disagrees with this file, stop and look at the raw message; the data wins.

## Status

**Confirmed on the live feed** (by Om, noted 2026-12-28):

- The connection works from India with no API key.
- The subscription acknowledgement has the form shown below.
- BTCUSD ask prices seen so far have one decimal, including `.0`.
- Sizes are integers.
- `a` arrives **before** `action`, unlike in Delta's own examples. The parser must
  not depend on field order.

**Still to confirm:** `seq` (including whether it counts per symbol), `cs`, bids,
and the update message.

Everything else below comes from Delta's documentation only.

## Connection

- URL: `wss://public-socket.india.delta.exchange`
- Limit: 150 connections per 5 minutes per IP address. Beyond it the server
  answers HTTP 429; we wait 10 minutes (the docs say 5 to 10).
- The server closes a connection with no activity in its first 60 seconds.
- At most 100 symbols per connection for this channel.
- Publish interval: 100 ms. No update is sent while the book is unchanged, so
  silence on a symbol is not an error; use the heartbeat to detect a dead connection.

## Messages we send

```json
{"type":"subscribe","payload":{"channels":[{"name":"ob_updates","symbols":["BTCUSD","ETHUSD"]}]}}
```

```json
{"type":"enable_heartbeat"}
```

## Messages we receive

**Subscription acknowledgement** (confirmed, for a BTCUSD-only subscription):

```json
{"channels":[{"name":"ob_updates","symbols":["BTCUSD"]}],"type":"subscriptions"}
```

**Rejected subscription** (from the docs, not seen live). It has the same `type` as
the acknowledgement, but the failed channel has an `error` text and no `symbols`.
One reply can mix accepted and rejected channels, so the recorder and the parser
must check **every** channel for `error`; `type` alone does not mean we are
subscribed.

Delta's example, copied exactly. The comma after the first `]` makes it invalid
JSON, so do not use it as a test input unchanged:

```text
{
    "type": "subscriptions",
    "channels": [
        {
            "name": "l2_orderbook",
            "symbols": [
                "BTCUSD"
            ],
        },
        {
            "name": "trading_notifications",
            "error": "subscription forbidden on trading_notifications. Unauthorized user"
        }
    ]
}
```

**Heartbeat**, about every 30 seconds once enabled. None for 35 seconds means the
connection is dead: reconnect.

```json
{"type":"heartbeat"}
```

**Snapshot**, the complete book, sent first after subscribing (example from the docs):

```json
{"action":"snapshot","a":[["16919.0","1087"],["16919.5","1193"],["16920.0","510"]],"b":[["16918.0","602"],["16917.5","1792"],["16917.0","2039"]],"ts":1671140718980723,"seq":6199,"sy":"BTCUSD","type":"ob_updates","cs":2178756498}
```

**Update**, the difference between the previous published book and this one, so
changes that cancel out within one 100 ms interval never appear (example from the docs):

```json
{"action":"update","a":[["16919.0","0"],["16919.5","710"]],"b":[["16918.5","304"]],"seq":6200,"sy":"BTCUSD","type":"ob_updates","ts":1671140769059031,"cs":3409694612}
```

**Error**: resubscribe that symbol after a few seconds.

```json
{"action":"error","symbol":"BTCUSD","type":"ob_updates","msg":"Snapshot load failed. Verify if product is live and resubscribe after a few secs."}
```

## Fields of snapshots and updates

| Field | Meaning |
|---|---|
| `type` | always `ob_updates` |
| `action` | `snapshot` or `update` |
| `sy` | symbol, for example `BTCUSD` (error messages use `symbol` instead) |
| `a` | asks, `[price, size]` pairs of strings, lowest price first |
| `b` | bids, `[price, size]` pairs of strings, highest price first |
| `seq` | sequence number; must be the previous one + 1, otherwise resubscribe |
| `ts` | exchange timestamp in microseconds |
| `cs` | checksum of the book after this message |

Size is the number of contracts now at that price, not the change. In an update,
size 0 means the level is deleted.

## Checksum

1. Take the first 10 levels of each side, or fewer if the book is smaller: asks
   from the lowest price up, bids from the highest price down.
2. Write each level as `price:size` and join the levels of one side with commas.
3. Join the sides as `asks|bids`.
4. `cs` is the CRC32 of that text as an unsigned 32-bit integer.

The snapshot above gives this text, whose CRC32 is 2178756498, equal to its `cs`:

```text
16919.0:1087,16919.5:1193,16920.0:510|16918.0:602,16917.5:1792,16917.0:2039
```

The price text matters: `16919.0` and `16919` give different checksums. The
checksum of an update describes the book after applying it, so checking one needs
an order book, which is outside Phase 1.
