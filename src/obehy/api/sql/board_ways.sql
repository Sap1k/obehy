-- Where each row of a board goes by: the main calls between it and its trip's last passenger
-- call or, with `arrivals`, since its first one (over the rail run's earlier parts), which is
-- the row's origin. The main ones are the busiest (by passenger calls in the release): each other
-- town's busiest, then the busiest stops in the board's and the trip's end's own towns, `via` of
-- them in the order of the way. Named as a printed board names them, short enough for one line:
-- another town by the town alone, a stop in the board's or the end's town without its town; a
-- stop whose name does not start with its town (a railway station) stands for itself.
WITH asked AS (
    SELECT x.*, l.municipality_name AS town
    FROM unnest(
        %(trip_ids)s::text[], %(service_dates)s::date[], %(sequences)s::integer[],
        %(locations)s::text[]
    ) AS x (trip_id, service_date, sequence, location_id)
    JOIN active.location l ON l.location_id = x.location_id
),
way AS (
    SELECT a.trip_id, a.service_date, a.sequence, 1 AS own, 0 AS part, c.sequence AS n,
           c.location_id
    FROM asked a
    JOIN active.trip_call c ON c.trip_id = a.trip_id AND c.passenger_service
        AND CASE WHEN %(arrivals)s THEN c.sequence < a.sequence ELSE c.sequence > a.sequence END
    UNION ALL
    SELECT a.trip_id, a.service_date, a.sequence, 0, p.run_part, c.sequence, c.location_id
    FROM asked a
    JOIN active.trip t ON t.trip_id = a.trip_id
    JOIN active.trip p ON p.run_key = t.run_key AND p.run_part < t.run_part
    JOIN active.service_date d
        ON d.service_id = p.service_id AND d.service_date = a.service_date
    JOIN active.trip_call c ON c.trip_id = p.trip_id AND c.passenger_service
    WHERE %(arrivals)s
),
-- Numbered from the trip's far end: its origin, or where it goes.
ordered AS (
    SELECT w.*, row_number() OVER (
               PARTITION BY trip_id, service_date, sequence
               ORDER BY x.way * own, x.way * part, x.way * n
           ) AS from_end
    FROM way w
    CROSS JOIN (SELECT CASE WHEN %(arrivals)s THEN 1 ELSE -1 END AS way) x
),
ends AS (
    SELECT o.trip_id, o.service_date, o.sequence, o.location_id, l.name,
           l.municipality_name AS town
    FROM ordered o
    JOIN active.location l ON l.location_id = o.location_id
    WHERE o.from_end = 1
),
passed AS (
    SELECT DISTINCT ON (o.trip_id, o.service_date, o.sequence, o.location_id)
           o.trip_id, o.service_date, o.sequence, o.location_id, o.from_end,
           a.town AS here, e.town AS there
    FROM ordered o
    JOIN ends e USING (trip_id, service_date, sequence)
    JOIN asked a USING (trip_id, service_date, sequence)
    WHERE o.location_id NOT IN (e.location_id, a.location_id)
    ORDER BY o.trip_id, o.service_date, o.sequence, o.location_id, o.from_end
),
stops AS (
    SELECT l.location_id, l.name, l.municipality_name AS town,
           coalesce((SELECT sum(m.calls) FROM active.location_mode m
                     WHERE m.location_id = l.location_id), 0) AS calls
    FROM active.location l
    WHERE l.location_id IN (SELECT location_id FROM passed)
),
towns AS (
    SELECT p.trip_id, p.service_date, p.sequence, p.location_id, p.from_end, s.calls,
           CASE WHEN NOT coalesce(starts_with(s.name, s.town || ','), false) THEN s.name
                WHEN s.town IN (p.here, p.there)
                THEN ltrim(substr(s.name, length(s.town) + 1), ', ')
                ELSE s.town END AS name,
           coalesce(s.town IN (p.here, p.there), false) AS near,
           row_number() OVER (
               PARTITION BY p.trip_id, p.service_date, p.sequence,
                            coalesce(s.town, p.location_id)
               ORDER BY s.calls DESC, p.location_id
           ) AS in_town
    FROM passed p
    JOIN stops s USING (location_id)
),
main AS (
    SELECT t.*, row_number() OVER (
               PARTITION BY trip_id, service_date, sequence
               ORDER BY near, calls DESC, location_id
           ) AS rank
    FROM towns t
    -- Another town once, by its busiest stop.
    WHERE t.near OR t.in_town = 1
),
vias AS (
    SELECT trip_id, service_date, sequence,
           array_agg(name ORDER BY CASE WHEN %(arrivals)s THEN from_end ELSE -from_end END) AS via
    FROM main
    WHERE rank <= %(via)s
    GROUP BY trip_id, service_date, sequence
)
SELECT a.trip_id, a.service_date, a.sequence,
       CASE WHEN %(arrivals)s THEN e.name END AS origin,
       coalesce(v.via, ARRAY[]::text[]) AS via
FROM asked a
LEFT JOIN ends e USING (trip_id, service_date, sequence)
LEFT JOIN vias v USING (trip_id, service_date, sequence)
