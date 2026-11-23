CREATE TABLE packing_templates (
  account_id VARCHAR(255) NOT NULL,
  id UUID NOT NULL,
  name VARCHAR(160) NOT NULL CHECK (btrim(name) <> ''),
  revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
  categories JSONB NOT NULL CHECK (jsonb_typeof(categories) = 'array'),
  source_key VARCHAR(255) CHECK (btrim(source_key) <> ''),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ,
  PRIMARY KEY (account_id, id),
  UNIQUE (account_id, source_key)
);

CREATE INDEX packing_templates_active_order_idx
  ON packing_templates (account_id, lower(name), id) WHERE deleted_at IS NULL;

CREATE TABLE packing_trips (
  account_id VARCHAR(255) NOT NULL,
  id UUID NOT NULL,
  name VARCHAR(160) NOT NULL CHECK (btrim(name) <> ''),
  revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
  template_id UUID NOT NULL,
  template_revision INTEGER NOT NULL CHECK (template_revision > 0),
  template_name VARCHAR(160) NOT NULL CHECK (btrim(template_name) <> ''),
  categories JSONB NOT NULL CHECK (jsonb_typeof(categories) = 'array'),
  starts_on DATE,
  ends_on DATE,
  creation_key UUID NOT NULL,
  creation_request_sha256 CHAR(64) NOT NULL CHECK (creation_request_sha256 ~ '^[0-9a-f]{64}$'),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ,
  PRIMARY KEY (account_id, id),
  UNIQUE (account_id, creation_key),
  FOREIGN KEY (account_id, template_id) REFERENCES packing_templates (account_id, id) ON DELETE RESTRICT,
  CHECK (starts_on IS NULL OR ends_on IS NULL OR starts_on <= ends_on)
);

CREATE INDEX packing_trips_active_history_idx
  ON packing_trips (account_id, created_at DESC, id) WHERE deleted_at IS NULL;
CREATE INDEX packing_trips_template_idx ON packing_trips (account_id, template_id);
