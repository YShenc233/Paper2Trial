# Measuring ticket overlap and handoff delay

`measure(events, now=...)` summarizes generic ticket metadata without reading a database, evidence, experiment output, token, or message body. The input must already be ordered by sequence number. The function validates the minimal `registered -> execute -> test -> review` state machine and returns only aggregate, JSON-compatible numbers.

## Use the local queue

Run `python -m paper2trial.tickets --db desk.sqlite throughput` with an existing ticket database. Match the lease and retry settings used to initialize the database. Python callers can use `store.throughput()`. It takes a single read snapshot, folds worker names to match queue identity checks, and passes only event metadata to the pure function. The generic function also handles overlaps from other event producers. TicketStore permits only one live ticket per worker.

The summary includes `open`, the number of registered tickets without final approval, including tickets blocked by the rework limit. The store adds `blocked` for those terminal rejections and `active_workers` for distinct holders with a live lease at the observation time. A ticket waiting on a blocked dependency stays open. Use `brief` to check its dependency chain.

The store also adds `pending_handoffs`. Each destination role shows its pending count and the age in seconds of the longest outstanding handoff. These counts exclude initial requests, reclaims, terminal rejections and unstarted dependencies. Completed handoffs are summarized separately in `roles`, so a slow pending claim cannot disappear into an average.

## What the time fields mean

- `worker_seconds` is the sum of occupied time for distinct worker identities. If one identity holds two tickets at once, its overlapping interval is counted once.
- `covered_seconds` is wall time with at least one worker holding a valid lease.
- `parallel_seconds` is wall time with at least two distinct workers holding valid leases.
- `peak_workers` is the largest number of distinct simultaneous lease holders. Intervals are half-open, so an end and a start at the same instant do not create artificial overlap.
- `mean_workers_while_covered` is `worker_seconds / covered_seconds`, or `None` when no positive-duration interval exists.

Every interval ends at the earliest of its closing event, original lease deadline, and `now`. A lease whose deadline has passed is not active even if its later `lease_expired` cleanup event is absent. A delayed cleanup is still timed to the original deadline. Zero-length leases and handoffs add no duration.

The three role summaries use the same identity-union rule within each role. A handoff starts when a completed stage makes the next stage available, or when test/review rejection returns the ticket to execute. It ends at the first successful claim of that new stage. The initial execute claim is not a handoff. Reclaim delay after release or expiration is not a handoff either.

## Small synthetic example

Suppose worker A holds ticket 1 from second 0 to 10 and ticket 2 from second 4 to 8. Worker B holds ticket 3 from second 6 to 12. A contributes 10 seconds because A's own leases are unioned. B contributes 6 seconds. The result is 16 worker-seconds, 12 covered seconds, 4 parallel seconds (seconds 6 through 10), a peak of 2, and a covered-time mean of `16/12` workers.

If execute completes at second 10 and test is first claimed at second 13, the test role receives one handoff and 3 wait-seconds. A release followed by a new test claim does not add another handoff.

## Validation and interpretation limits

The function rejects duplicate registration, events before registration, nested leases on one ticket, closing without a claim, wrong role or worker, stage skips, execute rejection, events after terminal approval, invalid lease timing, decreasing sequence or time, booleans disguised as numbers, non-finite numbers, and malformed fields. Sequence numbers must increase but need not be consecutive. One worker may validly hold different tickets at the same time.

These figures measure recorded lease occupancy and stage handoff delay only. Measuring token usage, utilization or scientific throughput requires separate data. A longer lease may include idle time, and parallel leases do not prove useful parallel work. No ticket ID, worker name, timestamp, lease token, or private text appears in the output.
