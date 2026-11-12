# Example queries

Schema: [`teststand/storage/schema.sql`](../teststand/storage/schema.sql). Open a results file with
`sqlite3 teststand.db`.

## Yield per batch

(`python -m teststand batch` fills `batches` and `units.batch_id`.)

```sql
SELECT b.id AS batch,
       COUNT(*) AS units,
       SUM(u.verdict = 'PASS') AS passed,
       ROUND(100.0 * SUM(u.verdict = 'PASS') / COUNT(*), 1) AS yield_pct
FROM batches b
JOIN units u ON u.batch_id = b.id
GROUP BY b.id
ORDER BY b.id;
```

## Failure Pareto by step and measurement

```sql
SELECT step_id, name, COUNT(*) AS failures
FROM step_results
WHERE verdict = 'FAIL'
GROUP BY step_id, name
ORDER BY failures DESC;
```

Units that ended in ERROR (communication, timeouts, trips) instead of a measured FAIL:

```sql
SELECT verdict, fail_reason, COUNT(*) AS n
FROM units
WHERE verdict IN ('ERROR', 'ABORTED')
GROUP BY verdict, fail_reason
ORDER BY n DESC;
```

## Distribution of one measurement

```sql
SELECT ROUND(value, 1) AS bin_um, COUNT(*) AS n
FROM step_results
WHERE step_id = 'position_accuracy' AND name = 'bidirectional_um'
GROUP BY bin_um
ORDER BY bin_um;
```

Mean, spread and limits in one line (σ via the variance identity; SQLite has no `STDEV`):

```sql
SELECT name,
       COUNT(*) AS n,
       AVG(value) AS mean,
       SQRT(AVG(value * value) - AVG(value) * AVG(value)) AS sigma,
       MIN(lo) AS lo, MAX(hi) AS hi
FROM step_results
WHERE name = 'repeatability_um'
GROUP BY name;
```

## Protocol traffic of one step

```sql
SELECT sim_t, dir, device, text, latency_ms, level
FROM protocol_log
WHERE unit_id = 1 AND step_id = 'power_on'
ORDER BY id;
```

Slowest instrument replies across all units:

```sql
SELECT device, text, ROUND(latency_ms, 2) AS ms, unit_id, step_id
FROM protocol_log
WHERE dir = 'rx'
ORDER BY latency_ms DESC
LIMIT 10;
```

Communication incidents (timeouts, retries, resyncs):

```sql
SELECT unit_id, step_id, sim_t, text
FROM protocol_log
WHERE dir = 'evt' AND level IN ('warn', 'error')
ORDER BY id;
```
