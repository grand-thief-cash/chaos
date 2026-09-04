# PhoenixA write-buffer coverage

## Selection rule

Buffering is appropriate only when all of the following hold:

- concurrent Artemis children produce repeated small requests for the same physical table;
- the write is an idempotent upsert and does not drive an immediate follow-up state transition;
- request validation can finish before enqueue, so an HTTP 200 never hides a known-invalid identity;
- requests at or above `write_buffer.direct_flush_threshold` can keep the synchronous path.

The threshold is configuration-driven. Controllers do not embed a second row-count limit.

When multiple accepted requests contain the same DAO conflict key, the merged flush keeps the last accepted row before issuing SQL. That matches ordered individual upserts and prevents PostgreSQL from rejecting a coalesced statement because one target row would be affected twice. Successful row counters still count every accepted input row.

## Buffered paths

| Dataset | Buffer key dimensions | Reason |
| --- | --- | --- |
| Bars | physical bars table | Existing high-volume fan-out path. |
| Industry weights / daily | source, taxonomy, market | Existing concurrent industry children. |
| Financial statements | table, source, statement type | Five market-wide AmazingData parents emit small child writes. |
| Corporate actions | table, source, action type | Dividend and rights-issue parents have the same fan-out and idempotent upsert shape. |
| Equity structure | table, source | Fifty-security history children can produce small incremental tails. |

## Paths intentionally left synchronous

| Dataset | Decision |
| --- | --- |
| Securities, taxonomy categories, mappings and constituents | Identity/control-plane writes invalidate caches and are consumed by later steps; completion must mean committed. |
| Research reports, feature values and Atlas records | They participate in explicit workflow/run state transitions; asynchronous acknowledgement would break state ordering. |
| Adjust factors and Long Hu Bang | Artemis already submits bounded 500-row chunks from a single worker. At the current configured threshold those requests use the direct path, with no concurrent small-request stream to combine. |
| Security events | The notice task normally submits a large already-deduplicated batch, so the direct path is both cheaper and more observable. |
| Capital flow, option data and domain observations | These are low-fan-out or single-request jobs. Buffering would mostly add the flush interval without reducing database transactions. |

## Failure and recovery contract

A buffer flush failure is not returned to an Artemis request that was already accepted. PhoenixA therefore records the logical table key, data category, row and submission counts, flush trigger, timestamp and error in both service logs and `/api/v2/buffer/stats`. Row payloads are never logged.

Failed entries are not retained in memory for automatic retry. Operators use the source/data type in the failure record to rerun the matching idempotent Artemis task. Counters are process-local and reset after PhoenixA restarts.

`pending_items` counts accepted requests that have not completed a flush; `pending_rows` counts their rows. A state with zero pending values and `flush_count = 1` is normal when all accepted rows have completed in one flush.
