-- Stop places whose name has every word asked, regardless of case and diacritics: a word of the
-- name starts with it ("hl" finds "hlavní") or, but for the first one, is an abbreviation of it
-- ("hlavní" finds "hl.").
-- Ranked by how many passenger calls they have and how well they match, less how far they are
-- from the point, if one is given (api-v1.toml `[stops]`). A station and the stop in front of it
-- (active.stop_group) are one result: the best-placed member, with its members (stations first)
-- and what calls at each.
WITH words AS (
    SELECT w.n, f.word,
           -- Spelled so that the trigram index can tell the first word by it.
           CASE WHEN w.n = 1 THEN '(^|[^[:alnum:]])' || f.word
                ELSE '\m(' || f.word || coalesce(
                    '|(' || (SELECT string_agg(left(f.word, k), '|')
                             FROM generate_series(1, length(f.word) - 1) AS k) || ')\.', ''
                ) || ')' END AS pattern
    FROM unnest(%(words)s::text[]) WITH ORDINALITY AS w (value, n)
    CROSS JOIN LATERAL (
        SELECT regexp_replace(control.obehy_fold(w.value), '[^[:alnum:]]', '', 'g') AS word
    ) f
    WHERE f.word <> ''
),
asked AS (
    SELECT (array_agg(pattern ORDER BY n))[1] AS first,
           array_agg(pattern) AS patterns,
           array_agg('\m' || word || '\M') AS whole,
           (array_agg('^' || word ORDER BY n))[1] AS start,
           string_agg(pattern, '.*' ORDER BY n) AS in_order,
           string_agg(word, ' ' ORDER BY n) AS folded,
           ST_SetSRID(ST_MakePoint(%(lon)s::float8, %(lat)s::float8), 4326)::geography AS point
    FROM words
),
found AS (
    SELECT l.location_id, l.name, l.geom, control.obehy_fold(l.name) AS folded, g.group_id
    FROM active.location l
    LEFT JOIN active.stop_group g ON g.location_id = l.location_id
    WHERE l.kind = 'stop_place'
        -- The first word by the trigram index, then all of them.
        AND control.obehy_fold(l.name) ~ (SELECT first FROM asked)
        AND control.obehy_fold(l.name) ~ ALL ((SELECT patterns FROM asked)::text[])
),
ranked AS (
    SELECT f.location_id, f.group_id,
           row_number() OVER (
               ORDER BY ln(1 + coalesce((
                       SELECT sum(m.calls)
                       FROM (SELECT f.location_id
                             UNION
                             SELECT o.location_id FROM active.stop_group o
                             WHERE o.group_id = f.group_id) x
                       JOIN active.location_mode m USING (location_id)
                   ), 0))::float8
                   + CASE WHEN btrim(regexp_replace(f.folded, '[^[:alnum:]]+', ' ', 'g')) = a.folded
                          THEN %(just)s::float8 ELSE 0 END
                   + CASE WHEN f.folded ~ ALL (a.whole) THEN %(whole)s::float8 ELSE 0 END
                   + CASE WHEN f.folded ~ a.start THEN %(start)s::float8 ELSE 0 END
                   + CASE WHEN f.folded ~ a.in_order THEN %(order)s::float8 ELSE 0 END
                   - CASE WHEN a.point IS NULL THEN 0 ELSE %(near)s::float8 * ln(
                         1 + coalesce(ST_Distance(f.geom::geography, a.point), 1e6)
                             / %(near_m)s::float8) END DESC,
                   similarity(f.folded, a.folded) DESC, f.name, f.location_id
           ) AS rank
    FROM found f
    CROSS JOIN asked a
),
best AS (
    SELECT DISTINCT ON (coalesce(group_id, location_id)) location_id, group_id, rank
    FROM ranked
    ORDER BY coalesce(group_id, location_id), rank
),
shown AS (
    SELECT location_id, group_id, rank FROM best ORDER BY rank LIMIT %(limit)s
)
SELECT l.location_id, l.name, l.kind, l.domain, l.municipality_name AS municipality,
       l.district_name AS district, l.latitude, l.longitude, l.coordinate_precision,
       ST_Distance(l.geom::geography, (SELECT point FROM asked)) AS distance_m,
       ARRAY(SELECT m.mode FROM active.location_mode m WHERE m.location_id = l.location_id)
           AS modes,
       (SELECT jsonb_agg(jsonb_build_object(
                   'location_id', ml.location_id, 'name', ml.name, 'domain', ml.domain,
                   'modes', ARRAY(SELECT m.mode FROM active.location_mode m
                                  WHERE m.location_id = ml.location_id))
                   ORDER BY g.station DESC, ml.name, g.location_id)
        FROM active.stop_group g
        JOIN active.location ml ON ml.location_id = g.location_id
        WHERE g.group_id = s.group_id) AS "group"
FROM shown s
JOIN active.location l ON l.location_id = s.location_id
ORDER BY s.rank
