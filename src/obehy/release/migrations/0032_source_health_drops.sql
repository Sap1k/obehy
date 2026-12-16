-- rt.source_health is written again (by the Rust worker), with what became of each minute's
-- entities: how many the declarative decoders read, and how many they dropped, by the required
-- value they lacked (`{"kind": 436}`). A source that changes its payload shows here first.

ALTER TABLE rt.source_health
    ADD COLUMN entities integer NOT NULL DEFAULT 0,
    ADD COLUMN dropped jsonb NOT NULL DEFAULT '{}'::jsonb;
