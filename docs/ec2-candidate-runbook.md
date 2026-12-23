# 0.12 Calendar concurrency release

The0.12 candidate binds all seven exact SQL migration hashes including007.
The current retained0.11 baseline is accepted only with its original six hashes;
legacy supported0.10 baselines still require their original five hashes. Schema
counts are respectively8,7,6 tables and unknown/changed checksums fail closed.
The publisher, image labels and manifest all use0.12.0. Real restored-clone migration
rehearsal runs twice before canonical DDL; no Calendar append receipts or historical
jobs are manufactured. Candidate/public acceptance retains complete heartbeat,
Todoist-management, browser/CORS, real two-tenant reads and Loop/comment gates.
Existing source/manual/reference rows and rollback ingress are preserved.

# 0.10.6 membership enforcement acceptance

Activate after the production Auth session resolver is live. The0.10.6 image,
publisher and schema-2 manifest share the package version. A retained0.10.5
baseline is accepted only when all five migration checksums match exactly.
Candidate/public gates retain heartbeat shape, browser preflight, real Todoist
reads, Loop/comment persistence, tenant isolation, backup/restore and Apache
rollback acceptance. Host tools must be installed from the reviewed commit
before staging the new release.

# 0.10.5 maintenance acceptance

The 0.10.5 release corrects only heartbeat serialization. Its schema-2 manifest
accepts a retained 0.10.4 baseline only when all five migration checksums match.
Candidate and public acceptance require the exact top-level healthy heartbeat
shape; restored backup, authenticated Todoist/Loop/comment operations, tenant
isolation and captured Apache rollback gates are unchanged.

# Guarded EC2 Lists release and upgrade

## Current 0.10.3 upgrade contract

The accepted 0.9.0 service already serves the canonical origin through the
existing EC2 Apache route. The upgrade preserves ALB, DNS, API Gateway and
Lambda aliases. No new credentials or provider schedule is created.

Publication requires the full CI gate below and a clean committed main. The
schema-2 manifest binds version 0.10.3, immutable ARM64 image, source revision
and the exact SHA-256 of all five migrations. The fixed host helper verifies
image labels and each migration inside the image. It reuses the retained Lists
bridge only after checking its Docker Compose ownership labels.

Before live migration the helper creates and restore-verifies a protected
PostgreSQL archive, compares existing Loop/reference counts and schema tables,
then runs the candidate's migrations twice against that restored scratch database.
The accepted three-table 0.9 schema is required. The migration ledger gains
SHA-256 checksums and an advisory lock. Only the known original 001 checksum
may bridge its legacy name-only ledger row; changed or unknown applied SQL
fails closed. All later checksums must match exactly.

The candidate starts on the unused fixed loopback port while the accepted 0.9
container remains available. Two distinct genuine Auth-issued tokens must have
more than ten minutes left at validation; mint fresh transient acceptance tokens
through the canonical issuer into the existing protected root-only files.
Acceptance includes actual Todoist Task Lists reads, persisted Loop create,
update and confirmed close, comment create/read, tags read, invalid-token 401,
foreign-tenant 404 and rejection of comments on a closed Loop. The uniquely
labelled closed Loop remains as release evidence. Approved source Loop seeding
is a separate identity-aware reconciliation step; the release never runs it.

After candidate acceptance, the installed helper supports the explicit upgrade:

```sh
sudo /usr/local/sbin/life2-lists-candidate --activate <full-committed-sha>
```

It requires the matching root-owned candidate receipt and restored rehearsal,
rechecks loopback identity and authenticated access, validates retained 0.9
public and manifest identity, captures the exact current Apache site, and changes
only its two matching fixed loopback target ports. Apache syntax must pass before
reload. Public HTTPS must then prove exact revision, heartbeat, tenant-owned
Loops/tags/Task Lists reads and negative authorization. Any failure restores the
captured site and reloads Apache. Additive schema, data, backups and the retained
0.9 container remain. A successful root-only activation receipt records both
revisions, immutable image and selected port. Further upgrades require a new
reviewed baseline contract.

The historical initial-deployment procedure below documents the retained
bootstrap and original ingress handoff; its empty database requirement applies
only to schema-1/version-0.9 manifests.

## Historical 0.9 bootstrap

This source package prepared a **candidate only** on the existing production
EC2 host. The initial bootstrap never changes Route 53, the API Gateway custom domain, the REST
Lambda `active` alias, ALB/WAF, or Apache. Installing host tools does not run
the candidate or select production ingress. The original canonical Lists 0.8.0 origin remained on Lambda until the separately accepted ingress handoff.

## Exact release contract

`scripts/ci-ec2-candidate.sh` requires clean local `main` and runs format,
lint, typecheck, a disposable real PostgreSQL migration and backup/restore
test, full Vitest coverage, build-artifact check, high-severity dependency
audit, Python release tests and PlantUML syntax. The host publisher additionally
requires the canonical external Colima profile and the reviewed AWS account.
`APPROVE_ECR_PUSH=YES scripts/publish-ec2-candidate.sh` builds Linux ARM64
from that clean commit, tags `git-<full-sha>`, pushes to the **exact**
`life2-lists` ECR repository, resolves its immutable digest, and writes
`release-output/<sha>/release.json` without credentials. The manifest binds
component, 0.9.0 version, full revision, exact digest, migration filename and
SHA-256 of `001_loops.sql`. Publication fails closed if the reviewed immutable
ECR repository is unavailable.

The host candidate helper must be separately installed from reviewed,
root-controlled source using `deploy/ec2/install-host-tools.sh`. Installation
places fixed root-owned tools under `/usr/local/libexec/life2-lists/`, an
entrypoint at `/usr/local/sbin/life2-lists-candidate`, and root-owned app
directories under `/srv/apps/life2-lists/`. Installing those tools is a live
host mutation and is not part of source verification. Uploaded release data is
only a mode-0600 JSON manifest in an uploader-owned mode-0700 staging directory.
The installed helper takes a no-follow snapshot, validates exact fields and
identity, and never executes uploaded code.
Run `bash deploy/ec2/install-host-tools.sh --check-source` before staging;
it compiles only the Python helpers and syntax-checks both shell scripts without
requiring root or changing the host.

## Protected inputs and identities

Before candidate staging, provision a **dedicated, initially empty**
`lists_service` database on the already existing
`personal-projects-postgresql` network, with four separate roles: restricted
runtime DML, schema migrator, read-only backup, and scratch-database restore.
The existing PostgreSQL host binding stays `127.0.0.1:5432`; no new public
database listener is needed. The restore role needs PostgreSQL `CREATEDB`
privilege and owns its uniquely named scratch database. `CREATEDB` is a
cluster-level grant, so review its breadth, role separation, capacity,
database backup retention and recovery before provisioning. The dedicated
production Lists database and four roles were provisioned on 2026-10-03; the
database was initially empty; current upgrades require the accepted 0.9 schema. Check the
dated implementation entries and inspect live state before staging.

The reviewed host-tool installer also installs `database_provision.py`. Its
fixed first-use procedure requires a root-owned, single-link mode-0600
`/srv/apps/life2-lists/shared/provision.env` under the root-owned mode-0700
`shared` directory. Supply exactly the three in-account Secrets Manager ARN
references named below, `LIFE2_ALLOWED_ACCOUNT_ID`, and four **distinct**
cryptographically generated, URL-safe database passwords of 40–128 characters:

```text
REST_API_TOKEN_SECRET_ARN=<reviewed ARN>
LIFE2_JWT_SIGNING_KEY_SECRET_ARN=<reviewed ARN>
TODOIST_TENANT_CATALOG_SECRET_ARN=<reviewed ARN>
LIFE2_ALLOWED_ACCOUNT_ID=<reviewed account identifier>
PGPASSWORD_RUNTIME=<private value>
PGPASSWORD_MIGRATOR=<private value>
PGPASSWORD_BACKUP=<private value>
PGPASSWORD_RESTORE=<private value>
```

Populate this file through a private operator channel. Never place values in
Git, a command argument, shell history, chat, or a test fixture; keep the
protected input for recovery. After separately installing reviewed host tools,
run the source syntax gate and the non-mutating plan first:

```sh
bash deploy/ec2/install-host-tools.sh --check-source
sudo /usr/bin/python3 /usr/local/libexec/life2-lists/database_provision.py \
  /srv/apps/life2-lists/shared/provision.env
```

Only after reviewing the fixed four-role grant plan and the cluster-wide
`CREATEDB` exposure, apply exactly once:

```sh
sudo /usr/bin/python3 /usr/local/libexec/life2-lists/database_provision.py \
  /srv/apps/life2-lists/shared/provision.env \
  --apply --acknowledge-restore-createdb
```

The command refuses any pre-existing Lists database, role, or output file. It
creates `lists_migrator` as database/schema owner, `lists_runtime` with only
table SELECT/INSERT/UPDATE/DELETE, `lists_backup` with table SELECT, and
`lists_restore` with no connection to the production Lists database. The
migrator's default privileges cover tables created by `001_loops.sql`.
PostgreSQL cannot scope `CREATEDB` to a database-name prefix: the restore
role receives that cluster privilege solely so the fixed host helper can
create and drop an unpredictable `lists_restore_*` scratch database. Keep its
credential only in `backup.env`, execute the helper as installed root-owned
code, and review this grant and database capacity before staging. The tool
then writes `runtime.env`, `migration.env`, and `backup.env` as separate
root-owned mode-0600 files without printing their values. A partial failure
requires private operator reconciliation; never rerun by dropping an existing
database or rotating a password blindly. The real isolated role and archive
test is `./scripts/test-postgres-integration.sh --roles-only`.

Place these exact root-owned, single-link mode-0600 files in the root-only
`/srv/apps/life2-lists/shared/` directory. The candidate validator parses
literal `KEY=value` lines; it never sources them as shell code or logs values.

| File                                     | Required keys                                                                                                                                                           | Consumer                          |
| ---------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------- |
| `runtime.env`                            | `SECRET_PROVIDER=aws`, `AWS_REGION=eu-west-1`, `HOST=0.0.0.0`, `PORT=3000`, runtime `DATABASE_URL`, existing REST/JWT/catalogue secret ARNs, `LIFE2_ALLOWED_ACCOUNT_ID` | API container only                |
| `migration.env`                          | migrator `DATABASE_URL`                                                                                                                                                 | One-shot migration container only |
| `backup.env`                             | `PGHOST_HELPER=127.0.0.1`, `PGDATABASE=lists_service`, backup/restore usernames and passwords                                                                           | Trusted host backup helper only   |
| `smoke-primary.jwt`, `smoke-foreign.jwt` | Two distinct, unexpired, real Auth-issued Life2 application tokens for separate tenants                                                                                 | Trusted host smoke helper only    |

The database URLs must target `postgres:5432/lists_service` from inside the
internal Docker network; the runtime and migrator URLs must use different
users. The helper rejects shell expansions, Compose interpolation characters,
extra fields, links, open modes,
foreign AWS regions/accounts, mismatched database names and an expiring smoke
JWT. Files must be renewed through a private operator channel, never chat or
logs. Confirm the host instance role still has narrowly scoped Secrets Manager
reads for these Lists references and ECR pull rights for the exact repository
before candidate staging. The host has IMDSv2 enabled with hop limit 2; confirm
the candidate container actually resolves credentials during genuine smoke.

## Candidate sequence

1. Confirm clean `main`, the full CI gate, immutable manifest, root-installed
   host tools, free loopback candidate port 43240 or 43241, sufficient `/srv`
   capacity, protected inputs and expected AWS account. The uploader invokes
   `APPROVE_LIVE_CANDIDATE=YES scripts/stage-ec2-candidate.sh`; the fixed host
   helper performs the rest. No host step runs from the uploaded checkout.
2. Re-read the active REST Lambda alias version and preserve it in the release
   result. Pull by ECR digest; verify Linux ARM64, OCI version/revision labels,
   `RepoDigests` and the migration bytes inside the image.
3. Take an exclusive mode-0600 PostgreSQL custom archive through the backup
   role. Validate its `PGDMP` header and `pg_restore --list`, restore it into a
   unique scratch database, compare public table counts and Loop row counts,
   then drop the scratch database. The first 0.9.0 release requires an empty
   target and rejects pre-existing public tables or Loop rows. Preserve the
   verified archive and its SHA-256.
4. Run the one-shot migration service on the PostgreSQL network using only
   `migration.env`. Start the API by exact digest using only `runtime.env` on
   the PostgreSQL and ingress bridge networks. Publish port 3000 solely to
   `127.0.0.1:43240` or `:43241` on the host; the migration service has no
   host port or ingress network. An unsuccessful candidate is stopped; its
   database backup is preserved. The additive migration is not silently
   reversed.
5. Run real loopback acceptance: exact `/version` revision, public heartbeat,
   authenticated ready and Todoist Task Lists reads, invalid-token 401,
   persisted Loop create/read/update/confirmed close, and cross-tenant 404
   using the second Auth token. The smoke leaves one uniquely labelled closed
   Loop as release evidence. The helper repeats the Lambda alias read and
   records `candidate-validated` only if it is unchanged. It does not select
   production ingress.

The original schema-1 path is limited to the first 0.9.0 migration into an empty
Lists database. The schema-2 upgrade described above supplies migration
checksums and an exact captured-route rollback.

## Ingress handoff and exact rollback

The original schema-1 package had no automated ingress activation. The
current API Gateway custom domain, A/AAAA Route 53 aliases, Lambda `active`
alias and published 0.8.0 version are the retained rollback route. Before any
future switch, capture the exact Route 53 A/AAAA record sets, API Gateway
domain/mapping, Lambda alias target, ALB listener rules/priority, wildcard ACM
certificate attachment, Apache site, WAF association and current canonical
TLS/authenticated responses in a protected change record. Terraform owns the
API Gateway domain and DNS aliases. Its explicit `rest_ingress_target`
selector changes only the A/AAAA alias targets while retaining the API Gateway
domain/mapping and REST Lambda `active` alias. Use the
[guarded ingress handoff](ingress-handoff.md), including its saved-plan
validator, to review ownership and limit the change to both DNS records.
Render and validate the [Apache vhost template](../deploy/ec2/apache/life2-lists.conf.template)
with the actual accepted candidate port; stage it with an ALB host rule without
selecting DNS. Verify the canonical host through a controlled Host-header
route first. Only then move A/AAAA together and prove signed-in Loops,
Shopping and Task Lists through public HTTPS.

If the public path fails, restore the **captured exact** A/AAAA aliases to the
API Gateway regional target and hosted-zone IDs, remove the Lists ALB host
rule and Apache vhost introduced by the switch, and verify the preserved REST
Lambda `active` alias still serves the previously accepted version. Recheck
canonical TLS, authenticated Todoist reads and negative authorization. Do not
drop the Lists database, undo the additive migration, delete the verified
backup, or retire the candidate as part of an ingress rollback.

Read the latest dated implementation entries for the current release state.
Before activation, recheck database roles, protected inputs, exact image and
host-tool revisions, dual-tenant smoke, Lists ALB/Apache routing, Terraform/DNS
ownership, and `/srv` capacity for image, backup, and rollback artifacts.

Production publication supports the bounded `REGISTRY_LOGIN_HOST=ssh://personal-projects` for registry authentication with an existing remote Buildx builder when the canonical developer VM cannot reach ECR. Other endpoints are rejected. Local development orchestration retains the canonical socket.

The 0.10.3 durability patch declares `restart: unless-stopped` on the API only.
Its reviewed repeat-upgrade baseline accepts exact 0.10.1 provenance, all five
matching migration checksums and the six-table schema. The restored migrations
remain idempotent and add no business rows. Existing tagged/comment release
fixtures and imported source Loops remain preserved. Before staging the patch,
stop only the retained 0.9 API to free its port; retain its container, image,
release and backup artifacts. Active 0.10.1 remains live throughout candidate
validation and is the captured-route rollback target for the patch.

The 0.10.3 repair gives the dedicated backup role SELECT on identity sequences, including future migrator-owned sequences. It grants no sequence usage or update rights. Existing installations apply the same fixed `BACKUP_SEQUENCE_GRANTS` as the migration owner before the guarded archive and restore gate. Browser preflight permits only `https://app.life-sqrd.com`, supported REST methods and Authorization/Content-Type; actual business requests still require bearer authentication and tenant ownership.

## 0.10.4 checksum bridge patch

The 0.10.4 release accepts the retained 0.10.3 schema-2 baseline only when all
five migration checksums match exactly. It preserves provenance, backup/restore,
real two-tenant provider/persistence acceptance and ingress rollback gates. The
legacy name-only migration ledger is bridged solely for the five reviewed exact
SQL digests; unknown or modified migrations remain rejected. Install the reviewed
host contract update before staging this patch. No new tables or provider jobs
are introduced. Preserve the accepted0.10.3 release and its captured ingress.

For exact pinned local release validation, `LIFE2_NODE_BIN_DIR` may select the
installed Node24.18.0/npm11.16.0 binary directory before CI. The existing major
version guard remains active and immutable runtime images keep their digest pin.

Public activation allows up to ten one-second complete acceptance attempts after
Apache graceful reload, which may briefly serve the retained generation. Every
attempt still requires exact new identity, real readiness, all tenant reads and
negative authorization. Exhaustion restores the captured ingress; no gate is waived.

Calendar's production stored-source tools use the canonical selected HTTPS Lists
origin. Unselected/recovery candidates never advertise a shared lists-api alias.
The maintained real PostgreSQL CI supplies CALENDAR_LOOP_TEST_DSN for its own
new lists_test loopback server (explicit nondefault port, databasepostgres), and
enables all12Calendar concurrency/CLI cases there. The previous explicit native
disposable-schema opt-in remains available when no DSN is supplied; CI never
falls through to that shared native server. Foreign saves retain typed
LoopNotFoundError and preserve original rows/references.

The0.12.1 packaging patch uses pinned Node24.22.2 and the reviewed APT2.6.2 update, retaining the0.12 schema/checksums and fixed candidate/ingress gates. The exact seven-migration0.12.0 baseline remains recognised. Prior unactivated images and their vulnerability scans stay retained; do not select them merely because publication passed.

## Explicit Calendar single-owner isolation profile (0.12.2)

The default remains two fresh genuine tenant JWTs, each checked by normal
service authentication. There is no automatic fallback when a second token is
missing, inactive or expired. Historical two-principal receipts remain intact.

For the separately explicit Calendar production authority
`Todoist:6hwGJ9CxJHj6Fg3R:6hwRG3hM6hqCHMQR`, the root operator may select
`--calendar-owner-sentinel` at BOTH staging and activation. Its matching
root600 `shared/calendar-owner-acceptance.json` must bind schemaVersion
`calendar-owner-sentinel/v1`, that authorityRef, the normal supplied token's
accountId/sub and an expiresAt integer no more than24 hours ahead. It documents
Codex execution within original approval, not a newly invented human receipt.
Normal live Auth membership/API verification precedes any fixture insertion.

This profile creates one closed, uniquely labelled DISPOSABLE Loop under a
random `calendar-release-sentinel:<uuid>` database namespace, with subject
`disposable-fixture-not-an-auth-principal`. It creates no Auth account, JWT,
external task or customer content. The namespace/ID must not already exist.
A root-private intent precedes SQL; a complete row/hash receipt follows. Own
principal positive CRUD/comment/tag/readiness/CORS checks remain; that same
principal must receive404 for sentinel GET/PATCH and comment GET/POST. Activation
repeats real negative/positive checks on candidate loopback and public HTTPS.
A before-delete row lock/complete JSON comparison and zero related/comment/
append-operation checks prevent cascade deletion of any changed row; any drift
fails closed and retains exact provenance for reconciliation. After each scope,
only the exact unchanged fixture is removed and its zero residual count verified.
No source/entity table is cleared, no foreign/customer row is touched, and no
provider or impersonated foreign-principal request occurs.

This is explicitly narrower evidence: it proves own-principal denial against a
real foreign DB namespace alongside fresh real PostgreSQL owner-isolation
regressions. It DOES NOT prove a second real person's current login, owning
positive read/write, provider membership or full two-sided current tenant flow.
Receipts expose the different acceptanceProfile and
secondPrincipalPositiveProven=false; a candidate validated under it cannot be
activated under another profile or by omitting the flag. It must be independently
reviewed as this contract; it is never silently treated as equivalent.

The0.12.2 patch also restores the full comment/CORS/Todoist/safe-heartbeat smoke
assertions for0.12.1 and0.12.2, preserving exact0.12.0/0.12.1 recovery recognition
and every existing schema/migration checksum. No domain schema changes.

## Lists relationship retention rehearsal (0.13.0)

The 0.13.0 manifest binds its own immutable image, the accepted 0.12.2 image and
revision, and all nine migration checksums. The seven pre-existing files must
match the retained release byte for byte. Historical candidate staging and
activation still have their original target and reject this successor manifest.

With separate owner authorization for protected host tooling and backup
custody, the installed root runner may run the isolated admission command with
an exact staged successor manifest.

```sh
sudo /usr/local/sbin/life2-lists-candidate \
  --prepare-relationship-retention /tmp/life2-lists-release-REVISION/release.json
```

This path checks the retained public version and health, local ingress
ownership, canonical migration ledger, and immutable candidate image. It uses
separate protected backup and restore roles, restores to an owned disposable
PostgreSQL database, runs the candidate's exact migrations there twice, and
compares the prior reference and tag assignment facts without exporting rows.
It retains the original backup and a private receipt. It renders a paused
API configuration for inspection without including a migration service. Live ingress, live migrations, Lambda,
DNS, and provider state are outside this command. A rehearsal receipt establishes
backup and compatibility evidence only and carries no activation permission.

A later cutover requires a separate authorized maintenance window and an exact
source/image receipt. Quiesce Lists traffic and verify the accepted predecessor
remains the only acting runtime. Use a fresh protected backup and an independently
verified scratch restore. Before a live migration commits, the old 0.12.2 image
is selectable only while the exact seven checksums and original schema remain.
After 008 and 009 have both committed, retain the exact 0.13.0 image with
`LISTS_RELATIONSHIP_ARCHIVE_WRITES=false`. It preserves active and archive reads
while pausing relationship archive and restore. A partial or drifted migration
holds ingress pending reconciliation of the exact candidate and durable ledger.
The old image reads archived relationships as active. Its physical deletes also
trip the new guards. Reselecting it on schema 008 or 009 is prohibited. A
pre-migration backup is a protected recovery source. Restoring it over an active
database can discard later writes and requires separate owner authorization.
The Calendar sentinel profile has separate scope and supplies no evidence for
this Lists release. Production readbacks stay passive within the authorized
health, readiness, version and protected connectivity boundaries.
