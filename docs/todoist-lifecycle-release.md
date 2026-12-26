# Todoist lifecycle deployment and rollback

Lists 0.15.0 retains the 0.14.0 section capability, migrations 001–009, existing
credential roles and browser routes. Its approved functional change is guarded
archive eligibility checks and individual task deletion with explicit acknowledgement of
Todoist's potentially irreversible subtask cascade. The archive endpoint returns a
conflict until Todoist can enforce zero open tasks atomically. Publish the exact
development-qualified tag only under fresh release authorization.

The manifest uses schema 5 and binds the exact accepted 0.14.0 revision,
immutable image and migration bytes. `LISTS_TODOIST_PREDECESSOR_MANIFEST`
must point to the protected 0.14.0 manifest. Run the existing
`scripts/publish-ec2-candidate.sh` gate from reviewed clean `main`.
Review the successor host-tool diff and install it through the existing
root-controlled procedure only when authorized. Retain the current host
tool files under their existing owner-controlled backup procedure.

The existing same-schema section prepare, activate and rollback commands
select the new profile by manifest schema. Preparation verifies the actual
0.14.0 listener, image, relationship guards, route and nine-migration ledger.
Only schema 5 reserves `127.0.0.1:43242`. The two existing release listeners
on 43240 and 43241 stay owned by their current generations. Preparation
checks the new listener before staging, requires Docker to bind that exact
loopback address, and fails if another process owns it. Do not select another
port or stop either retained runtime. Preparation verifies the backup and
rehearses migrations only in an isolated scratch restore, twice, with exact
cleanup readback. No live database migration is required.

Only passive `/version` and `/health/heartbeat` HTTP checks run against the
candidate and public production route for schema 5. The readiness result
retains its native protected database/provider checks. Functional, authentication
and browser gates run in development. Activation verifies the two root Apache proxy directives for Lists and
changes only their exact target to `127.0.0.1:43242`. It retains the exact
0.14.0 runtime and original ingress bytes, preserves the older 0.13.0
generation, leaves the alias unchanged, and restores the original ingress
if the public candidate readback fails. A verified
rollback restores 0.14.0 ingress and confirms its public version and heartbeat.
It cannot recover any Todoist tasks already deleted by an authorized user.

Deploy Lists first, then the matching Webapp lifecycle copy and the MCP
successor on its qualified lineage. Webapp development uses the established
same-origin Lists proxy. Production Webapp uses the existing Lists HTTPS
origin and CORS. Keep the frontend/MCP deployment coordinated with the API so
only the confirmed action is offered. If rollback is required, restore MCP and
Webapp consumer versions alongside Lists and reconcile any user operation
whose provider outcome is uncertain.
