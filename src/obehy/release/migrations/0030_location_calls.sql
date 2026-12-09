-- How many passenger calls each location has by each mode: how busy it is, by which stop search
-- ranks and a board picks the stops a trip goes by. Loads derive it (load._derive); counting
-- those of the loads in place takes a few minutes on a national release, so it is done before
-- the table is locked.
CREATE TEMPORARY TABLE location_calls (
    load_id integer, location_id text, mode text, calls integer
) ON COMMIT DROP;

DO $$
DECLARE
    loaded integer;
BEGIN
    FOR loaded IN SELECT DISTINCT load_id FROM static.location_mode ORDER BY load_id LOOP
        EXECUTE format(
            'INSERT INTO location_calls '
            'SELECT %1$s, c.location_id, r.mode, count(*) FROM static.trip_call_l%1$s c '
            'JOIN static.trip_l%1$s t ON t.trip_id = c.trip_id '
            'JOIN static.route_l%1$s r ON r.route_id = t.route_id '
            'WHERE c.passenger_service GROUP BY c.location_id, r.mode', loaded);
    END LOOP;
END
$$;

ALTER TABLE static.location_mode ADD COLUMN calls integer NOT NULL DEFAULT 0;
UPDATE static.location_mode m SET calls = n.calls
FROM location_calls n
WHERE (m.load_id, m.location_id, m.mode) = (n.load_id, n.location_id, n.mode);

-- The active view, over the published loads (activation rewrites it with every other view).
DO $$
DECLARE
    loads text;
BEGIN
    SELECT string_agg(x.load_id::text, ', ') INTO loads
    FROM control.publication p, unnest(ARRAY[p.jdf_load_id, p.czptt_load_id]) AS x (load_id)
    WHERE x.load_id IS NOT NULL;
    EXECUTE format(
        'CREATE OR REPLACE VIEW active.location_mode AS SELECT location_id, mode, calls '
        'FROM static.location_mode WHERE %s',
        CASE WHEN loads IS NULL THEN 'false' ELSE format('load_id IN (%s)', loads) END);
END
$$;
