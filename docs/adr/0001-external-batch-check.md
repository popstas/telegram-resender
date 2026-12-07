# External batch check over HTTP, fail-open

Before a batch is delivered, an instance with `flush_check` POSTs the batch text to an external URL and drops the batch only on HTTP 200 with `decision: "drop"`; any error, timeout or other answer delivers it. Source-specific rules (who already read or answered a message) live in the external service, not in resender, which stays a generic forwarder (Stas 2026-12-07: keep source specifics out of resender, check externally). Fail-open because a broken checker must never hide incoming messages: the cost of a miss is one extra delivered batch.
