-- An alert can name our own location (namespace `obehy:location`), which is itself its target
-- where the active load has it: DÚK's stops are matched to ours outside the release
-- (src/obehy/data/realtime/duk-stops.csv). Otherwise the rows of 0018.

CREATE OR REPLACE VIEW rt.alert_target AS
SELECT a.source, a.alert_id, e.ordinal::integer AS ordinal, e.kind, e.service_date,
       k.feed, k.public_id AS target_id
FROM rt.alert a
CROSS JOIN LATERAL ROWS FROM (
    jsonb_to_recordset(a.entities) AS (kind text, namespace text, identifier text, service_date date)
) WITH ORDINALITY AS e (kind, namespace, identifier, service_date, ordinal)
CROSS JOIN control.publication p
CROSS JOIN LATERAL (
    SELECT 'jdf'::text AS feed, j.public_id
    FROM static.source_key j
    WHERE j.load_id = p.jdf_load_id
        AND j.namespace = e.namespace AND j.identifier = e.identifier
        AND j.entity_kind = CASE e.kind WHEN 'stop' THEN 'location' ELSE e.kind END
        AND coalesce(e.service_date, (now() AT TIME ZONE 'Europe/Prague')::date)
            BETWEEN j.valid_from AND j.valid_to
    UNION ALL
    SELECT 'czptt'::text, c.public_id
    FROM static.source_key c
    WHERE c.load_id = p.czptt_load_id
        AND c.namespace = e.namespace AND c.identifier = e.identifier
        AND c.entity_kind = CASE e.kind WHEN 'stop' THEN 'location' ELSE e.kind END
        AND coalesce(e.service_date, (now() AT TIME ZONE 'Europe/Prague')::date)
            BETWEEN c.valid_from AND c.valid_to
    UNION ALL
    SELECT CASE l.load_id WHEN p.jdf_load_id THEN 'jdf' ELSE 'czptt' END, l.location_id
    FROM static.location l
    WHERE l.load_id IN (p.jdf_load_id, p.czptt_load_id)
        AND e.kind = 'stop' AND e.namespace = 'obehy:location'
        AND l.location_id = e.identifier
    OFFSET 0
) k;
