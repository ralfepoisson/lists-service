ALTER TABLE lists_tag_assignments
  ADD COLUMN version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
  ADD COLUMN archived_at TIMESTAMPTZ;

CREATE TABLE lists_tag_assignment_events (
  account_id VARCHAR(255) NOT NULL,
  tag_id UUID NOT NULL,
  entity_kind VARCHAR(16) NOT NULL,
  list_id VARCHAR(256) NOT NULL,
  entity_id VARCHAR(256) NOT NULL,
  assignment_version INTEGER NOT NULL,
  action VARCHAR(16) NOT NULL CHECK (action IN ('archive', 'restore')),
  actor_sub VARCHAR(255) NOT NULL,
  occurred_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (account_id, tag_id, entity_kind, list_id, entity_id, assignment_version),
  FOREIGN KEY (account_id, tag_id, entity_kind, list_id, entity_id)
    REFERENCES lists_tag_assignments(account_id, tag_id, entity_kind, list_id, entity_id)
);

CREATE FUNCTION reject_tag_assignment_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Tag assignments must be archived with their current version' USING ERRCODE = 'check_violation';
END;
$$;

CREATE TRIGGER tag_assignment_delete_guard BEFORE DELETE ON lists_tag_assignments
  FOR EACH ROW EXECUTE FUNCTION reject_tag_assignment_delete();
