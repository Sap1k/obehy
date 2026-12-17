-- The trips one rides through from a trip on the date, in order, `step` < 0 before it and > 0
-- after: from each, the trip an in-seat transfer (type 4) links it to, else the nearest part of
-- its rail run (a train path also goes on by replacement bus, which is no in-seat transfer),
-- each only if it runs on the date. Rail parts have both; road trips (a national line running
-- on abroad, THRU-R006) only the transfer.
WITH RECURSIVE
after (trip_id, step, path) AS (
    SELECT %(trip_id)s::text, 0, ARRAY[%(trip_id)s::text]
    UNION ALL
    SELECT n.trip_id, a.step + 1, a.path || n.trip_id
    FROM after a
    CROSS JOIN LATERAL (
        SELECT c.trip_id
        FROM (
            SELECT x.to_trip_id AS trip_id, NULL::smallint AS part
            FROM active.transfer x
            WHERE x.transfer_type = 4 AND x.from_trip_id = a.trip_id
            UNION ALL
            SELECT o.trip_id, o.run_part
            FROM active.trip t
            JOIN active.trip o ON o.run_key = t.run_key AND o.run_part > t.run_part
            WHERE t.trip_id = a.trip_id
        ) c
        WHERE c.trip_id <> ALL (a.path)
            AND EXISTS (
                SELECT 1
                FROM active.trip r
                JOIN active.service_date d ON d.service_id = r.service_id
                WHERE r.trip_id = c.trip_id AND d.service_date = %(service_date)s
            )
        ORDER BY c.part NULLS FIRST, c.trip_id
        LIMIT 1
    ) n
    WHERE a.step < 16
),
before (trip_id, step, path) AS (
    SELECT %(trip_id)s::text, 0, ARRAY[%(trip_id)s::text]
    UNION ALL
    SELECT n.trip_id, b.step - 1, b.path || n.trip_id
    FROM before b
    CROSS JOIN LATERAL (
        SELECT c.trip_id
        FROM (
            SELECT x.from_trip_id AS trip_id, NULL::smallint AS part
            FROM active.transfer x
            WHERE x.transfer_type = 4 AND x.to_trip_id = b.trip_id
            UNION ALL
            SELECT o.trip_id, o.run_part
            FROM active.trip t
            JOIN active.trip o ON o.run_key = t.run_key AND o.run_part < t.run_part
            WHERE t.trip_id = b.trip_id
        ) c
        WHERE c.trip_id <> ALL (b.path)
            AND EXISTS (
                SELECT 1
                FROM active.trip r
                JOIN active.service_date d ON d.service_id = r.service_id
                WHERE r.trip_id = c.trip_id AND d.service_date = %(service_date)s
            )
        ORDER BY c.part DESC NULLS FIRST, c.trip_id
        LIMIT 1
    ) n
    WHERE b.step > -16
)
SELECT trip_id, step FROM before WHERE step < 0
UNION ALL
SELECT trip_id, step FROM after
ORDER BY step
