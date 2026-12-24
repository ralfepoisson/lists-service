# Scoped Lists 0.14.0 section release

Lists 0.14.0 adds actual project section reads and optional section task filtering.
It is an additive API successor to the exact accepted 0.13.0 release. It does not
introduce a database migration, change provider project colours, or change
relationship retention responsibilities. The nine 0.13.0 migration files and
all security/runtime dependency pins remain unchanged.

## Release identity and unchanged storage

`release_contract.py` schema 4 accepts only version 0.14.0 and an exact distinct
0.13.0 predecessor revision/image. Both releases must contain the same nine
migration hashes. The older schema 3 relationship release remains restricted to
its 0.12.2 predecessor. Generic initial/upgrade staging and activation do not
accept either successor; their dedicated paths remain separate.

The protected same-schema runner requires the current ten public tables, the
nine exact ledger entries, and all four relationship lifecycle protections.
It retains the existing `LISTS_RELATIONSHIP_ARCHIVE_WRITES=true` mode. It never
runs migrations against the live database. A fresh custom-format dump is restored
into a uniquely named disposable database. The candidate's migrations are replayed
twice only there; original relationship facts, all migration identities, table
and row counts must match. A private backup sidecar `<dump>.restore.jsonl` records the exact scratch database
identity before creation, then creation and verified absence (or a blocked cleanup).
Its hash is bound into the protected section rehearsal receipt. Keep it for exact
identity recovery if cleanup is interrupted. Both normal and failed rehearsal cleanup independently
read back the exact scratch database identity to prove absence. A concurrent live
fact change can safely reject rehearsal; inspect the retained healthy release
before planning a fresh attempt.

## Source publication and immutable candidate

Use the existing configured authoritative origin, inspect live and remote
revisions, and publish the reviewed scoped source without force pushes. The
publisher continues to require a clean local `main`. An isolated clean-main build
view of the exact published candidate can satisfy this requirement without
modifying another checkout or its work. The root collection's real `compose.yaml`
and `scripts/life2-colima-runtime.sh` are parent dependencies; record their exact
bytes and hashes if copied into an isolated build view. The runtime helper is a
no-op for Colima selection on Linux and does not create or operate a VM.

```sh
export LISTS_SECTION_PREDECESSOR_MANIFEST=/private/evidence/accepted-0.13.0-release.json
python3 deploy/ec2/release_contract.py verify-section-predecessor \
  "$LISTS_SECTION_PREDECESSOR_MANIFEST" migrations
POSTGRES_BIN_DIR=/usr/lib/postgresql/18/bin ./scripts/ci-ec2-candidate.sh
APPROVE_ECR_PUSH=YES ./scripts/publish-ec2-candidate.sh
```

Run AWS commands under the established temporary publishing/audit profile with
inherited AWS access-key variables cleared. Account 154596858576, region
eu-west-1, existing ECR repository `life2-lists`, ARM64, exact source revision,
immutable image digest, SBOM, provenance and normal security scan gates remain
mandatory. Do not infer publication or deployment approval from IAM capability.

## Protected host preparation and genuine authentication

The existing repository-owned installer now also installs `section_release.py`
and the unchanged `relationship_cutover.py`. Review and install exact published
source through the existing root-controlled directory workflow; preserve the
old host-tool hashes and source for rollback. `--check-source` only checks syntax.
The runner retains fixed tool paths, root ownership/modes, non-executing manifest
loading, private environment files, separate runtime/migrator/backup/restore
roles, secret-reference validation and the nonblocking existing
`shared/relationship-rehearsal.lock`. Never reclaim a held lock.

Before preparation, create the exact candidate release directory root:root 0700
and its immutable `release.json` root:root 0600. A separately reviewed supported
fresh normal login installs a new transient root:root 0600
`/srv/apps/life2-lists/releases/<revision>/acceptance.jwt`, bound to those exact
manifest bytes/revision and the intended normal member. The token must have more
than ten minutes remaining. Never copy a production JWT from a browser or another
release, replace `shared/smoke-primary.jwt`, reuse a Calendar sentinel authority,
print credentials, change the normal owner/tenant, or bypass authentication.
Remove this exact transient token in a finally step and independently read back
its absence. Read-only API/browser checks require actual owner data but must not
save over an owner's production dashboard or mutate provider projects/tasks.

## Same-schema blue/green preparation and activation

Preparation verifies the exact current public 0.13.0 identity, protected retained
manifest and enabled cutover Compose, running container image/mode/port,
component-owned ingress network, AWS account and unchanged Lambda alias. It uses
only the other free fixed loopback listener (43240 or 43241) and does not stop
the retained active container. Occupied ports and newer/divergent live source
require coordination; do not remove another generation to make room.

```sh
APPROVE_LIVE_CANDIDATE=YES ./scripts/stage-ec2-candidate.sh
# Stage dispatches schema 4 to --prepare-section-release.
sudo /usr/local/sbin/life2-lists-candidate \
  --activate-section-release <exact-revision> --section-preflight
sudo /usr/local/sbin/life2-lists-candidate \
  --activate-section-release <exact-revision>
```

The read-only candidate gate proves exact version/revision, heartbeat, readiness,
invalid-JWT rejection, actual accessible projects/sections, project membership,
filtered tasks equal the selected section of the real unfiltered task set,
cross-project and absent/stale section rejection, and real browser CORS reads.
It deliberately creates no fixtures and sends no mutation requests. Actual
sections and another accessible project are required; lack of them is an honest
acceptance gap, not fabricated evidence. Frontend priority intersection,
configuration persistence and multi-widget colours require separate authenticated
UI acceptance against the compatible Webapp candidate.

Activation requires matching protected rehearsal/backup hashes and current
acceptance less than thirty minutes old. It rechecks current schema, exact
candidate image/write mode, old live identity, route/config bytes and fresh
authenticated API evidence. Only the two existing Lists Apache loopback targets
change. ALB, DNS, Lambda aliases and other services remain intact. Public exact
identity, heartbeat and the complete read-only acceptance are rerun after reload;
a failure restores the exact former Apache bytes and checks the retained 0.13.0
identity. Success and rollback receipts contain no credentials or provider IDs.
Do not blindly retry a release that already has an activation receipt.

## Rollback without data replacement

The old immutable 0.13.0 image/container, its enabled Compose, the original Apache
configuration and fresh backup are retained. Because this successor does not
change schema, normal rollback only changes the exact Lists route; no database
restore, data migration, relationship mode change, container stop or volume
operation is necessary.

```sh
sudo /usr/local/sbin/life2-lists-candidate \
  --rollback-section-release <exact-0.14.0-revision> --section-preflight
sudo /usr/local/sbin/life2-lists-candidate \
  --rollback-section-release <exact-0.14.0-revision>
```

Rollback refuses a different/newer public revision, image/mode/schema drift,
changed Apache configuration or alias, or an existing rollback receipt. It
verifies both immutable containers and the retained 0.13.0 heartbeat first. If
rollback public acceptance fails, it restores the successor route. Rehearsal-age
limits govern activation; a later rollback is governed by exact current source,
route and schema rather than restoring an old database snapshot.

## Evidence and scope

Retain source/remote receipts, exact manifests and image digests, test outputs,
SBOM/provenance/scans, protected rehearsal/activation/rollback receipts, backup
hash and cleanup absence readbacks. Report served URLs/versions/revisions and
independent rerun results accurately. Native mobile is unchanged. No general
migration or unrelated component release belongs to this task.
