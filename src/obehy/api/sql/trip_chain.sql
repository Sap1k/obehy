-- The trips one rides through from a trip on the date, in order, `step` < 0 before it and > 0
-- after (docs/TRIP_LINKS.md; the worker's Index::chain): from each, of the trips an in-seat link
-- (active.trip_link) takes it on to (or from) that run on the date and are not in the chain yet,
-- the one of the lowest rank (then trip ID), at most 16 each way. `ambiguous` on every row:
-- which trip goes on as which is unknown, a tie of the lowest rank at a trip of the chain,
-- either way. Every lookup is by one trip's links (the trip_link indexes).
WITH RECURSIVE
after (trip_id, step, path) AS (
    SELECT %(trip_id)s::text, 0, ARRAY[%(trip_id)s::text]
    UNION ALL
    SELECT n.trip_id, a.step + 1, a.path || n.trip_id
    FROM after a
    CROSS JOIN LATERAL (
        SELECT l.to_trip_id AS trip_id
        FROM active.trip_link l
        WHERE l.from_trip_id = a.trip_id AND l.kind = 'in_seat'
            AND l.to_trip_id <> ALL (a.path)
            AND EXISTS (
                SELECT 1
                FROM active.trip t
                JOIN active.service_date d ON d.service_id = t.service_id
                WHERE t.trip_id = l.to_trip_id AND d.service_date = %(service_date)s
            )
        ORDER BY l.rank, l.to_trip_id
        LIMIT 1
    ) n
    WHERE a.step < 16
),
before (trip_id, step, path) AS (
    SELECT %(trip_id)s::text, 0, (SELECT array_agg(trip_id) FROM after)
    UNION ALL
    SELECT n.trip_id, b.step - 1, b.path || n.trip_id
    FROM before b
    CROSS JOIN LATERAL (
        SELECT l.from_trip_id AS trip_id
        FROM active.trip_link l
        WHERE l.to_trip_id = b.trip_id AND l.kind = 'in_seat'
            AND l.from_trip_id <> ALL (b.path)
            AND EXISTS (
                SELECT 1
                FROM active.trip t
                JOIN active.service_date d ON d.service_id = t.service_id
                WHERE t.trip_id = l.from_trip_id AND d.service_date = %(service_date)s
            )
        ORDER BY l.rank, l.from_trip_id
        LIMIT 1
    ) n
    WHERE b.step > -16
),
chain AS (
    SELECT trip_id, step FROM before WHERE step < 0
    UNION ALL
    SELECT trip_id, step FROM after
),
-- Each trip of the chain's in-seat links, either way, to (from) trips running on the date.
linked AS (
    SELECT c.trip_id, 'next' AS way, l.rank
    FROM chain c
    JOIN active.trip_link l ON l.from_trip_id = c.trip_id
    WHERE l.kind = 'in_seat' AND l.to_trip_id <> c.trip_id
        AND EXISTS (
            SELECT 1
            FROM active.trip t
            JOIN active.service_date d ON d.service_id = t.service_id
            WHERE t.trip_id = l.to_trip_id AND d.service_date = %(service_date)s
        )
    UNION ALL
    SELECT c.trip_id, 'previous', l.rank
    FROM chain c
    JOIN active.trip_link l ON l.to_trip_id = c.trip_id
    WHERE l.kind = 'in_seat' AND l.from_trip_id <> c.trip_id
        AND EXISTS (
            SELECT 1
            FROM active.trip t
            JOIN active.service_date d ON d.service_id = t.service_id
            WHERE t.trip_id = l.from_trip_id AND d.service_date = %(service_date)s
        )
),
-- Two links of a trip's lowest rank one way: a tie.
ties AS (
    SELECT 1
    FROM linked k
    WHERE k.rank = (SELECT min(m.rank) FROM linked m WHERE m.trip_id = k.trip_id AND m.way = k.way)
    GROUP BY k.trip_id, k.way
    HAVING count(*) > 1
)
SELECT trip_id, step, EXISTS (SELECT 1 FROM ties) AS ambiguous
FROM chain
ORDER BY step
