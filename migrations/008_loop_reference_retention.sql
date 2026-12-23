ALTER TABLE loop_related_records ADD COLUMN archived_at TIMESTAMPTZ;

CREATE TABLE loop_reference_lifecycle_events (
  loop_id UUID NOT NULL REFERENCES loops(id),
  record_kind VARCHAR(32) NOT NULL,
  record_id VARCHAR(256) NOT NULL,
  loop_version INTEGER NOT NULL,
  action VARCHAR(16) NOT NULL CHECK (action IN ('archive', 'restore')),
  label VARCHAR(256) NOT NULL,
  ordinal SMALLINT NOT NULL CHECK (ordinal >= 0),
  actor_sub VARCHAR(255) NOT NULL,
  occurred_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (loop_id, record_kind, record_id, loop_version)
);

CREATE FUNCTION reject_loop_reference_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Loop references must be archived with their current version' USING ERRCODE = 'check_violation';
END;
$$;

CREATE TRIGGER loop_reference_delete_guard BEFORE DELETE ON loop_related_records
  FOR EACH ROW EXECUTE FUNCTION reject_loop_reference_delete();
