-- Which trip a trip goes on as (ddl.DERIVED_TABLES, docs/TRIP_LINKS.md): an in-seat transfer
-- (type 4, rank 0), else a later part of the same rail run, ranked by how many parts later. A
-- run is a chain of these links, as the API shows it (api/sql/trip_chain.sql) and the realtime
-- worker follows it. Loads derive it on each partition before ATTACH (load._derive); here it is
-- derived for the loads already loaded. It replaces 0033's transfer indexes, which only the
-- API's chain read.

DROP INDEX static.transfer_from_trip;
DROP INDEX static.transfer_to_trip;

CREATE TABLE static.trip_link (
    load_id integer NOT NULL,
    from_trip_id text NOT NULL,
    to_trip_id text NOT NULL,
    kind text NOT NULL,
    source text NOT NULL,
    rank smallint NOT NULL,
    PRIMARY KEY (load_id, from_trip_id, to_trip_id)
) PARTITION BY LIST (load_id);
CREATE INDEX trip_link_to ON static.trip_link USING btree (load_id, to_trip_id);

DO $$
DECLARE
    loaded integer;
BEGIN
    FOR loaded IN
        SELECT l.load_id FROM control.load l
        WHERE l.status = 'loaded'
            AND to_regclass(format('static.trip_l%s', l.load_id)) IS NOT NULL
        ORDER BY l.load_id
    LOOP
        EXECUTE format(
            'CREATE TABLE static.trip_link_l%1$s (LIKE static.trip_link '
            'INCLUDING DEFAULTS, CHECK (load_id = %1$s))', loaded);
        EXECUTE format(
            'INSERT INTO static.trip_link_l%1$s '
            '(load_id, from_trip_id, to_trip_id, kind, source, rank) '
            'SELECT DISTINCT ON (from_trip_id, to_trip_id) %1$s, from_trip_id, to_trip_id, '
            '''in_seat'', source, rank FROM ('
            'SELECT x.from_trip_id, x.to_trip_id, ''transfer'' AS source, 0::smallint AS rank '
            'FROM static.transfer_l%1$s x WHERE x.transfer_type = 4 '
            'AND x.from_trip_id <> x.to_trip_id '
            'AND EXISTS (SELECT 1 FROM static.trip_l%1$s f WHERE f.trip_id = x.from_trip_id) '
            'AND EXISTS (SELECT 1 FROM static.trip_l%1$s t WHERE t.trip_id = x.to_trip_id) '
            'UNION ALL '
            'SELECT a.trip_id, b.trip_id, ''run'', (b.run_part - a.run_part)::smallint '
            'FROM static.trip_l%1$s a JOIN static.trip_l%1$s b '
            'ON b.run_key = a.run_key AND b.run_part > a.run_part'
            ') l ORDER BY from_trip_id, to_trip_id, rank, source', loaded);
        EXECUTE format(
            'ALTER TABLE static.trip_link_l%1$s ADD PRIMARY KEY (load_id, from_trip_id, to_trip_id)',
            loaded);
        EXECUTE format(
            'CREATE INDEX trip_link_l%1$s_to ON static.trip_link_l%1$s (load_id, to_trip_id)',
            loaded);
        EXECUTE format(
            'ALTER TABLE static.trip_link ATTACH PARTITION static.trip_link_l%1$s '
            'FOR VALUES IN (%1$s)', loaded);
    END LOOP;
END
$$;

-- The active view, over the published loads (activation rewrites it with every other view).
DO $$
DECLARE
    loads text;
BEGIN
    SELECT string_agg(x.load_id::text, ', ') INTO loads
    FROM control.publication p, unnest(ARRAY[p.jdf_load_id, p.czptt_load_id]) AS x (load_id)
    WHERE x.load_id IS NOT NULL;
    EXECUTE format(
        'CREATE OR REPLACE VIEW active.trip_link AS '
        'SELECT from_trip_id, to_trip_id, kind, source, rank FROM static.trip_link WHERE %s',
        CASE WHEN loads IS NULL THEN 'false' ELSE format('load_id IN (%s)', loads) END);
END
$$;
ANALYZE static.trip_link;
