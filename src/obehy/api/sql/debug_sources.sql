-- Polls per source channel over a window, summed, with the entities the declarative decoders
-- read and those they dropped, by the required value they lacked.
WITH h AS (
    SELECT * FROM rt.source_health WHERE minute >= %(since)s
),
drops AS (
    SELECT source, channel, jsonb_object_agg(key, n ORDER BY key) AS dropped
    FROM (
        SELECT h.source, h.channel, d.key, sum(d.value::bigint) AS n
        FROM h CROSS JOIN LATERAL jsonb_each_text(h.dropped) AS d
        GROUP BY h.source, h.channel, d.key
    ) by_key
    GROUP BY source, channel
)
SELECT h.source, h.channel, min(h.minute) AS first_minute, max(h.minute) AS last_minute,
       sum(h.polls)::integer AS polls, sum(h.errors)::integer AS errors,
       sum(h.rows)::integer AS rows, max(h.lag_ms) AS max_lag_ms,
       avg(h.lag_ms)::float AS mean_lag_ms, sum(h.entities)::bigint AS entities,
       coalesce(d.dropped, '{}'::jsonb) AS dropped
FROM h
LEFT JOIN drops d USING (source, channel)
GROUP BY h.source, h.channel, d.dropped
ORDER BY h.source, h.channel
