-- A trip's in-seat chain (api/sql/trip_chain.sql): the in-seat transfers (type 4) that leave a
-- trip and those that reach it. The static transfer table had only its primary key.

CREATE INDEX transfer_from_trip ON static.transfer USING btree (load_id, from_trip_id);
CREATE INDEX transfer_to_trip ON static.transfer USING btree (load_id, to_trip_id);
ANALYZE static.transfer;
