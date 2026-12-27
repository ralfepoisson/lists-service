# Packing Lists

Packing Lists is a new Lists-owned workflow alongside the existing Shopping,
Task Lists and Loops areas. The current domain checkpoint can build an
independent named trip from a template version, set a specific item state, and
calculate category and overall counts. Migration 010 adds the Lists-owned
schema. The PostgreSQL adapter creates and reads trips within an account and
supports owner-scoped template creation, listing, opening, duplication, editing
and retirement. Template edits use revision checks. Import replay keeps the
owner's later edits and respects retirement. The offline importer takes a
private Notion capture and requires an explicit owner and capture SHA-256. Trip edits,
check-state updates, history and retirement run against PostgreSQL. The authenticated
REST API exposes templates and trips. Webapp wiring remains pending.

## Persistence and planned API contract

- Store named templates and named trip instances in the existing Lists
  PostgreSQL service, scoped by the verified Life² account. Copy category and
  item data at trip creation and retain source template identity, version and
  display name. Template deletion must preserve existing trip records.
- Implement owner-scoped create, list, open, edit and recoverable delete for
  templates and trips. Support template duplication, optional trip dates and
  ordered editable categories and items. Make those actions reachable from
  the relevant screen.
- Keep writes within the aggregate transaction. Use explicit desired item
  state, a stable creation idempotency key and version checks for edits and
  ordering. An exact retry is safe. A stale conflicting write returns a
  recoverable conflict and the client retains its edit draft.
- Item and category identities are scoped to their containing record. Ordering
  is explicit and deterministic. Zero-item progress is 0 of 0. Optional items
  count when present. Trip-specific additions live only in that trip.
- Import the current Notion source once per explicitly selected owner using a
  stable source key. Preserve its ordered categories, exact wording and source
  provenance. Keep the owner-specific payload out of the source tree. No
  ongoing Notion connection is needed by the feature.
- Use Life² Webapp's existing authenticated Lists integration. Give packing
  trips and template management distinct views. Creation and confirmed
  deletion use the established modal and notification pattern. Verify keyboard
  access, focus restoration, persistence and history in a signed-in mobile-size
  browser.

The logical ERD records the schema and the same-account template foreign key.
The schema stores optional dates, row revisions, tombstones and the trip creation
request hash and key. The API validates the ordered snapshot and derives the owner from the verified
Life² session. The OpenAPI specification describes request and response shapes.

## Authenticated REST

- `GET/POST /v1/packing/templates` lists and creates templates.
- `GET/PUT/DELETE /v1/packing/templates/{id}` opens, replaces or retires one.
- `POST /v1/packing/templates/{id}/duplicate` copies the selected revision.
- `GET/POST /v1/packing/trips` lists history and creates a named snapshot.
- `GET/PUT/DELETE /v1/packing/trips/{id}` opens, replaces or retires one.
- `PATCH /v1/packing/trips/{id}/check-state` sets the desired checkbox state.

Use the current returned revision as the numeric `If-Match` header for changes
to existing records, including template duplication. Deletion also requires
`X-Confirm-Destructive-Action: true`. Trip creation accepts a client-generated
UUID in `creationKey`. Reuse it for retries of the same creation. Successful
trip responses include per-category and overall progress.

## Trip history and revisions

Trip history includes every active trip in newest-created order, including
completed and undated trips. A trip-level edit replaces the submitted ordered
snapshot under its current revision. Setting an item to its current state
returns the existing trip without incrementing its revision. A stale request
that would change the current state returns a conflict. Retiring a trip keeps
its tombstone and source link in storage while removing it from ordinary history.

## One-time private import

After applying the Lists schema to the intended database, configure
`DATABASE_URL` using the established local secret handling, then run:

```sh
npm run --silent import:packing-template -- ACCOUNT_ID /absolute/private/capture.json SHA256
```

The production image also includes `/app/import-packing-template.cjs`. After
the migration, run it as a one-off operator command with the protected database
configuration and a private read-only capture file available in that process:

```sh
node /app/import-packing-template.cjs ACCOUNT_ID /absolute/private/capture.json SHA256
```

Use the account ID from the intended Life² account and the expected SHA-256
from the verified capture receipt. The normalized Notion page ID identifies
the source for that account. The command verifies bytes before importing and
returns the resulting template ID, revision and import disposition. Retain the
private capture and receipt for provenance. A retry preserves the current
template, including edits and retirement.

### Release admission

Packing Lists 0.16.0 adds migration 010 to the released Lists 0.14.0
Sections ledger. Migrations 001–009 retain their exact bytes. The offline
`emit-packing-manifest` command binds the packing candidate digest and all ten
migration hashes to the exact Sections predecessor digest and revision.
The protected relationship and Sections activators retain their own schemas.

Before admitting a packing release, rehearse a protected backup and restore
against the exact running predecessor, verify that the 010 migration replays
cleanly, and preserve the original Sections and relationship rows. Confirm
that the retained application can read its prior routes with 010 applied and
that restoring the ingress target retains packing rows for recovery. Verify
the approved candidate on development data and confirm the account target
before importing the private Notion capture through the protected importer.
