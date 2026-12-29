# Feed protocol: Delta Exchange India, `ob_updates`

Source: <https://docs.delta.exchange/>, section `ob_updates`. If real data
disagrees with this file, stop and look at the raw message; the data wins.

All example messages below are **made up**: they have the real format, but not real
data, because Delta's terms of use restrict republishing it.

## What the live feed showed

From a 20-minute recording of BTCUSD and ETHUSD on 2026-12-28 (12,177 messages, checked
with `scripts/verify_capture.py`) and a few short test connections:

| Question | Answer |
|---|---|
| Is `seq` per symbol? | Yes. Each symbol has its own counter, and each update adds exactly 1. No gap in 5,545 BTCUSD and 6,388 ETHUSD updates. |
| Do snapshot checksums match? | Yes, 4 of 4: one per symbol in this recording, and one per symbol at the start of the next one. There are few because a snapshot is sent only after subscribing. |
| Are decimals constant per symbol? | Yes. BTCUSD prices always had 1 decimal, ETHUSD prices always 2 (274,424 prices). Zeros at the end are kept: `101.0`, `3400.50`. Sizes are always whole numbers. |
| What does an update look like? | About 22 changed levels on average, often on one side only: the other side is then `[]`. A size of `"0"` deletes a level. Both sides stay sorted from the best price. |

Also seen:

- The fields always arrive in alphabetical order (`a`, `action`, `b`, `cs`, `seq`, `sy`,
  `ts`, `type`), unlike in Delta's examples. The parser must not depend on any order.
- **Different from Delta's docs:** heartbeats come about every 5 seconds, not 30, and
  have two extra fields. Our limit of 35 seconds without a heartbeat still works.
- **A symbol that does not exist is acknowledged like a real one**, but never gets a
  snapshot. Only the missing snapshot shows a typing mistake.
- **Subscribing again to a symbol gives no new snapshot.** Unsubscribing and then
  subscribing does, within about 0.2 seconds. The new snapshot has the `seq` of the
  last update.

**Still to confirm:** that `cs` of an *update* matches the book after applying it. This
needs an order book (`scripts/reference_book.py`, planned).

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

`"type":"unsubscribe"` has the same form as `"type":"subscribe"`.

## Messages we receive

**Subscription acknowledgement**:

```json
{"channels":[{"name":"ob_updates","symbols":["BTCUSD","ETHUSD"]}],"type":"subscriptions"}
```

**Rejected subscription.** It has the same `type` as the acknowledgement, but the
failed channel has an `error` text and no `symbols`. One reply can mix accepted and
rejected channels, so the recorder and the parser must check **every** channel for
`error`; `type` alone does not mean we are subscribed.

```json
{"channels":[{"name":"ob_updates","symbols":["BTCUSD"]},{"error":"made-up reason","name":"no_such_channel"}],"type":"subscriptions"}
```

**Unsubscribed**, the reply to `"type":"unsubscribe"`:

```json
{"channels":[{"name":"ob_updates","symbols":["BTCUSD"]}],"type":"unsubscribed"}
```

**Heartbeat**, about every 5 seconds once enabled (Delta's docs say 30). None for 35
seconds means the connection is dead: reconnect.

```json
{"ts_origin":1700000000000000,"ts_publish":1700000000000000,"type":"heartbeat"}
```

**Snapshot**, the complete book, sent first after subscribing:

```json
{"a":[["101.5","40"],["102.0","15"],["103.0","8"]],"action":"snapshot","b":[["101.0","25"],["100.5","60"],["99.0","5"]],"cs":3253545260,"seq":500,"sy":"BTCUSD","ts":1700000000000000,"type":"ob_updates"}
```

**Update**, the difference between the previous published book and this one, so
changes that cancel out within one 100 ms interval never appear. This one deletes the
ask at 101.5 and changes the sizes at 102.0 and 101.0:

```json
{"a":[["101.5","0"],["102.0","20"]],"action":"update","b":[["101.0","30"]],"cs":3000724639,"seq":501,"sy":"BTCUSD","ts":1700000000100000,"type":"ob_updates"}
```

**Error**: resubscribe that symbol after a few seconds.

```json
{"action":"error","msg":"made-up reason","symbol":"BTCUSD","type":"ob_updates"}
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

The snapshot above gives this text, whose CRC32 is 3253545260, equal to its `cs`:

```text
101.5:40,102.0:15,103.0:8|101.0:25,100.5:60,99.0:5
```

The price text matters: `101.0` and `101` give different checksums. The
checksum of an update describes the book after applying it, so checking one needs
an order book, which is outside Phase 1.
