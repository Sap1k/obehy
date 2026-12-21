-- A two-column station board shows a platform and a track together, often with the same number
-- (`2 / 2`). The key of platform evidence left out which of the two a value is, so equal ones were
-- kept as one row. The label joins the key. Rows already merged stay as they are: which of them
-- stood for both is not known.
ALTER TABLE history.platform_evidence DROP CONSTRAINT platform_evidence_pkey;
ALTER TABLE history.platform_evidence ADD PRIMARY KEY
    (feed, key_namespace, key, service_date, location_id, visit_n, event_type, label, value);
