# Life2 Lists Service

Public `GET /version` publishes schema version `1`, the SemVer from
`package.json`, and the immutable Lambda/container release revision without
requiring Todoist access or authentication.

`lists-service` is a private, tenant-scoped shopping-list, task-list, and Loop service.
Todoist is the sole system of record for list and task content. Loops are separate
Lists-owned PostgreSQL records: they retain the required outcome, due date, and
opaque references to related tasks, entities, assets, documents, and other Life2 records without copying those records or
connecting to Plaud. An external AI agent may use Life2 MCP to create or update
Loops after it has independently read a Plaud note; closing a Loop requires an
explicit confirmation that the outcome happened.
Loop profile comments are append-only Lists-owned records, attributed using
the verified user's subject and email. They accept up to 4000 characters, are
visible only within the Loop's tenant, and become read-only after closure.
The `/v1/loops/{loopId}/comments` GET/POST endpoints serve the profile UI;
record association is managed after creating the Loop. Migration 005 widens the
existing reference-kind constraint to include `asset`; Master Data remains the
owner of Asset content. For Task Lists,
each Todoist project visible through a tenant's server-managed connection is a
named list. Email-agent task creation accepts an optional UUID `Idempotency-Key`, forwarded
as Todoist `X-Request-Id`. Linked-task feedback uses
`POST /v1/task-lists/{listId}/tasks/{taskId}/comments` with `{content}` and the
same optional key. Lists validates current task membership before mutation;
comments remain Todoist-owned. A retry must retain its key and payload, and
callers must retain durable action state. This boundary has unit coverage; real
provider replay acceptance is separately required.

Task Lists also exposes live project sections through
`GET /v1/task-lists/{listId}/sections`. The response contains only `{id, listId, name}`
for active sections of that currently visible project. Task reads accept optional
`sectionId` and return only tasks in that section. The adapter verifies current
project access and section membership; unavailable/deleted/moved sections return
`TASK_SECTION_NOT_FOUND` (404), never an unfiltered fallback. Omit the query to
preserve all-section behavior, including existing dashboards. Sections and task
membership remain Todoist-owned; no section data is persisted by Lists.

Task responses optionally include `priority` from 1 (highest) through
4 (lowest). Todoist's inverse API scale is normalized at the adapter; an absent
provider value stays omitted. No priority-write controls are added. Shopping,
Task Lists, REST automation, and Alexa all resolve a
protected server-side tenant catalogue entry. REST automation and each Alexa
deployment are explicit tenant-bound service principals; neither can select an
account at request time. The same object-oriented
application layer powers:

- an authenticated REST API for the Life2 webapp, mobile app, and personal automations; and
- an `en-GB` Alexa custom skill for adding, reading and completing shopping-list items.

REST and Alexa entry points already emit JSON operational records with request
id, channel, operation, status, and elapsed milliseconds. They do not log
authorization headers, Todoist tokens, list content, request bodies, or tenant
profile data.
Lambda sends these stdout records to its configured CloudWatch log group; the
local REST process writes the same JSON format to stdout. Dynamic list/task/item
identifiers are reduced to route templates. Re-run the focused boundary with
`npm test -- --run tests/adapters/JsonConsoleLogger.test.ts`.

`POST /api/v1/search` supplies bounded workspace-search results over the acting
tenant's visible list names and active task content. It requires a verified
Life2 JWT, ignores caller-supplied tenant identifiers, and returns allowlisted
route targets rather than arbitrary URLs.

This project is not created by, affiliated with, or supported by Doist.

The Loop implementation has local source and disposable PostgreSQL verification;
the current production REST Lambda remains the earlier Shopping/Task Lists
release. On 31 July 2026,
the deployed local Lists boundary used the configured Todoist project to accept
nine real item mutations and return all nine through a confirming active-list
read. On 8 August 2026, REST Lambda version 2 from commit `67e8ba7` passed
direct candidate acceptance and canonical TLS/authenticated read verification
in production. Alexa invocation and CI remain unverified.

## Project-section production successor

The scoped 0.14.0 release preserves the accepted 0.13.0 relationship schema,
retention protections and runtime security pins. See the
[protected same-schema release runbook](docs/ec2-sections-release-runbook.md)
for exact predecessor checks, fresh backup/restore, read-only authenticated
acceptance, immutable publication and routing rollback. Production activation
still requires explicit human release authority and independent verification.

## Production URL contract

The canonical production origin for the REST API is
`https://lists.life-sqrd.com`.

Terraform owns the API Gateway regional custom domain and Route53 aliases for
this hostname. The explicit `rest_ingress_target` selector keeps both A/AAAA
aliases on the current API Gateway route until a separate, authenticated EC2
candidate and ALB/Apache path are accepted. The API Gateway domain/mapping and
REST Lambda `active` alias are retained for exact DNS rollback. See the
[guarded ingress handoff](docs/ingress-handoff.md). The raw API Gateway
endpoint is disabled.

## Scope

The service repository includes authenticated transient PDF rendering but
deliberately excludes an owned web/mobile UI. The separate Life2 webapp consumes
its REST and PDF contracts. Version 1 still excludes Alexa's built-in
shopping list, deprecated Alexa List Management APIs, browser-managed Todoist OAuth
onboarding, LLM matching, product lookup, purchasing, scanning,
meal planning, and inventory management.

Todoist completed-item operations cover the configured rolling history window,
which defaults to 90 days. The current official Todoist completed-history API
requires a bounded interval of no more than three months and archive access may
depend on the Todoist plan.

## Architecture

```text
Alexa custom skill ---> Alexa Lambda adapter --\
                                                 > ShoppingListService
API Gateway HTTP API -> REST Lambda adapter ----/           |
                                                             v
                                               ShoppingListRepository
                                                             |
                                                             v
                          tenant catalogue -> protected token -> Todoist API v1
```

The domain and application layers know nothing about Alexa, API Gateway,
Lambda, Secrets Manager, or Todoist transport. Separate REST and Alexa Lambda
entry points share domain and transport primitives while retaining distinct
identity boundaries. REST derives Task Lists tenancy only from a verified Life2
JWT `accountId`, resolves that account in a protected server-side catalogue,
then loads the separately protected Todoist token named by the catalogue entry.
Legacy Shopping uses the verified or service-principal `accountId` to select a
tenant token, then resolves the configured Shopping project within only that
provider account. Alexa uses its deployment-bound account in the same way.

See the [architecture guide](docs/architecture.md), authoritative
[package diagram](docs/architecture/solution-architecture.puml),
[logical ERD](docs/architecture/erd.puml), and
[architecture decisions](docs/README.md#architecture-decisions).

## Prerequisites

- Node.js `24.22.2` and npm `11.16.0`
- Terraform `1.10` or newer
- AWS CLI v2 with credentials for the target account
- an AWS region supported by Alexa-hosted Lambda endpoints, normally
  `eu-west-1` for an `en-GB` skill
- a Todoist account and dedicated shopping-list project
- an Amazon Developer account for Alexa testing

Install the exact JavaScript dependencies:

```bash
npm ci
```

## Todoist setup

### Tenant-scoped Shopping and Alexa

1. Choose a dedicated Todoist project name, for example `Household Shopping`.
2. Open Todoist **Settings → Integrations → Developer** and copy the personal
   API token.
3. Store the token in the separately protected secret referenced by that
   tenant's catalogue entry. Do not put it in this repository, Terraform
   variables, shell history, or a populated `.env` file.
4. Prefer an existing project's stable ID as the catalogue
   `shoppingProjectId`. When only `shoppingProjectName` is configured, service
   initialization reuses the one exact match or creates the project if no
   exact match exists. Multiple exact matches remain a configuration error.

If only the exact project name is known, resolve it once:

```bash
TODOIST_TOKEN_SECRET_ARN=arn:aws:secretsmanager:REGION:ACCOUNT:secret:NAME \
TODOIST_PROJECT_NAME='Household Shopping' \
npm run resolve:project
```

The explicit utility prints only the resolved ID and never creates a project.
Persist that value as the acting account's catalogue `shoppingProjectId` when
stable-ID operation is preferred. Name-based service initialization from
`shoppingProjectName` resolves or creates once per process; normal item
operations never scan all projects.

The implementation uses the current unified Todoist API v1 at
`https://api.todoist.com/api/v1`, bearer authentication, cursor pagination,
`POST /tasks/{id}/close`, `POST /tasks/{id}/reopen`, and bounded completed
history. See [Todoist contract notes](docs/api.md#todoist-provider-contract).

### Tenant Task Lists catalogue

Task Lists does not reuse the static automation identity or accept a provider
token from the browser. Provision a protected JSON catalogue whose only field
is `connections`; every entry must contain exactly one unique `accountId`, one
`tokenSecretRef`, and exactly one `shoppingProjectId` or `shoppingProjectName`.
Store each referenced token in its own protected secret
and grant the REST runtime access only to the catalogue and explicitly listed
tenant token secrets. A missing account entry is `not_connected`; it never
falls back to another tenant's token.

Authenticated `/v1/task-lists` operations enumerate the connected tenant's
existing Todoist projects, create projects, and let callers list, add, edit,
complete and reorder their tasks. Task Lists can delete an exact task and
its subtasks after explicit confirmation and cascade acknowledgement. Only
projects with zero open tasks and no visible active subprojects can be
archived. Todoist's archive is separate from task completion and retains
completed history. See the [REST contract](docs/api.md#todoist-provider-contract)
for the remaining provider concurrency limit.

### Todoist lifecycle release

Lists 0.15.0 extends 0.14.0 on the same nine PostgreSQL migrations. The
protected same-schema controller validates the active predecessor manifest,
exact OCI digest, database guards, backup checksum and scratch restore
absence. It keeps the predecessor available for ingress rollback and
requires a free alternate listener before preparation. The 0.15.0 production
observations are limited to exact version and heartbeat. The lifecycle
operations themselves are exercised in development. See the [operator
sequence](docs/todoist-lifecycle-release.md).

## AWS secrets

Create the runtime credentials and tenant catalogue:

- Tenant connection catalogue: JSON containing unique `accountId`,
  `tokenSecretRef`, and per-tenant Shopping project selectors; it contains no
  Todoist token values.
- One separately protected Todoist token secret for every catalogue entry.
- Strong REST bearer token: readable only by the REST function and bound by
  configuration to one explicit `accountId` service principal.
- Base64-encoded Life2 HS256 signing key: readable only by the REST function.

Use the AWS console's masked secret editor, or a secret-safe operational
workflow approved for the workstation. Terraform accepts only secret
references and never provisions their values. The signing-key secret must contain the
same base64 text used by the Auth Service's `LIFE2_JWT_SIGNING_KEY_BASE64`;
never expose it to the browser. Generate the REST token with a
cryptographically secure password generator; do not reuse another credential.

Copy `.env.example` only as a reference. Never commit a populated `.env`.

## Local development

The local entry points use the real Todoist boundary. There is no pretend
provider mode. They default to AWS Secrets Manager; set `SECRET_PROVIDER=file`
to use absolute paths to read-only local secret files through the same
`SecretProvider` port. Export the placeholder configuration names shown in
`.env.example` through your normal secure environment mechanism, then run:

```bash
npm run dev:rest
npm run invoke:alexa -- tests/fixtures/alexa/launch-request.json
```

For the fixture invocation, set `ALEXA_SKILL_ID` to the fixture application ID
or update the placeholder in a private, uncommitted fixture.

The Life2 root launcher provides the supported container integration. Its
preferred configuration is a protected tenant catalogue plus a directory of
separate tenant token files. The former one-account files remain a
backward-compatible local bootstrap format and are converted into the same
catalogue boundary before startup:

- `.life2-local/secrets/lists-todoist-token`; and
- `.life2-local/config/lists-allowed-account-id`.

The launcher mounts secrets read-only, derives the JWT verification-key file
from the same local Auth signing key, generates or validates the local
catalogue whose token references point at read-only mounted files, and routes
`/api/lists/` through Nginx.

The migration runner records a SHA-256 checksum for each applied SQL file.
For databases migrated by the earlier name-only runner, it backfills a missing
checksum only when migrations 001–005 still match their accepted immutable
source bytes. An edited migration or an unknown name fails the integrity gate
before later migrations run.

Engineering work must follow the
[implementation guidelines](docs/implementation/implementation_guidelines.md)
and record completed slices in the
[implementation log](docs/implementation/implementation_log.md).

## Quality commands

```bash
npm run format:check
npm run lint
npm run typecheck
npm test
npm run test:coverage
npm run build
npm audit --audit-level=critical
terraform -chdir=terraform fmt -check -recursive
terraform -chdir=terraform init -backend=false
terraform -chdir=terraform validate
plantuml -checkonly docs/architecture/solution-architecture.puml docs/architecture/erd.puml
```

The coverage gate for Loops requires a real PostgreSQL database. On this Mac,
`./scripts/test-postgres-integration.sh --coverage` creates and removes an
isolated Postgres.app 18 cluster, applies the current Lists migrations twice, and runs the
complete suite with real persistence. Set `POSTGRES_BIN_DIR` if Postgres.app is
installed elsewhere. Plain `npm test` skips only that disposable-database spec;
it cannot establish the Loop repository's persistence behavior.

After restarting the local Lists API, `node scripts/accept-loop-comments-local.mjs`
verifies the actual HTTP comment lifecycle through the fixed local web proxy.
It reads the protected local signing key in memory, creates one isolated tenant
fixture, checks persisted readback and author/tenant/closure guards, then closes
that fixture after its recorded outcome is verified. It accepts no production
origin and never prints keys or bearer tokens.

`npm run build` creates the local REST bundle, the Alexa Lambda bundle, and a
`dist/rest-package/` directory containing the REST Lambda plus PDFKit's
standard-font and colour-profile data. The local image copies the same data
beside `local-rest.cjs`; Terraform archives `rest-package/` so PDF generation
does not depend on build-time `node_modules`. `npm run verify:build` fails if a
required runtime asset is missing.

The opt-in live Todoist read-only readiness command requires an explicit flag
and a dedicated test project:

```bash
LIFE2_RUN_LIVE_TODOIST_SMOKE=1 \
TODOIST_TOKEN_SECRET_ARN=arn:aws:secretsmanager:REGION:ACCOUNT:secret:TEST \
TODOIST_LIVE_TEST_PROJECT_ID=DEDICATED_TEST_PROJECT_ID \
npm run test:live:todoist
```

It never runs in CI. Unit and component tests intercept only the provider
boundary and do not establish that real credentials, Todoist, AWS, or Alexa
work.

## Terraform production release

The `0.9.0` Loops checkout cannot be published through the current production
Terraform yet. The REST Lambda has no VPC attachment and Terraform provides no
Lists PostgreSQL database, private network path, protected database credential,
or migration execution gate. Its current `DATABASE_URL` startup requirement
would prevent the candidate from initializing. Before any `--plan` or
`--candidate` for this revision, review and provision a dedicated Lists database
with backup and tenant isolation, connect Lambda through approved private
networking while preserving outbound Todoist/Secrets Manager access, deliver
the database credential without placing it in Terraform state, execute and
verify migration `001_loops.sql` against that database, then prove the candidate
with authenticated Loop reads and writes before alias activation. None of those
production prerequisites is supplied by this checkout.

A separate [guarded EC2 candidate package](docs/ec2-candidate-runbook.md)
prepares an immutable 0.9.0 image and a candidate-only runtime on the existing
PostgreSQL network. It includes a one-time, root-installed database provisioner
that refuses existing Lists data and writes separate protected runtime,
migration and backup credentials. A disposable real PostgreSQL role and archive
gate runs with `./scripts/test-postgres-integration.sh --roles-only` even when
JavaScript dependencies are unavailable. Source tooling does not itself select
ingress. The production database/roles and scoped host permission now exist,
but migration and candidate acceptance still need two distinct fresh Auth
tenant JWTs at the protected host paths. The separate
[ingress handoff](docs/ingress-handoff.md) stays source-only until those gates
pass. The Lambda `active` alias stays
on the accepted release until authenticated candidate and public acceptance.

Production uses a versioned, encrypted S3 backend with native lock files and
published Lambda versions behind an explicit `active` alias. Never put secret
values in Terraform variables or state. Copy `deploy/production.env.example`
outside the repository, replace only identifiers/ARNs, and make it mode 0600.

Bootstrap the dedicated state bucket once and sync each protected local secret
into Secrets Manager without printing it:

```bash
./scripts/bootstrap-production-state.sh BUCKET eu-west-1
./scripts/sync-production-secret.sh SECRET_NAME /absolute/mode-0600/value eu-west-1
```

Then, from a clean local `main`, publish without changing the active alias:

```bash
./scripts/deploy-production.sh /absolute/mode-0600/production.env --plan
./scripts/deploy-production.sh /absolute/mode-0600/production.env --candidate
```

The script runs the complete quality gate under exact Node 24.22.2/npm 11.16.0
in the digest-pinned build container. Invoke the reported candidate version
directly with an API Gateway v2 event: require public `/health` and
`/health/heartbeat` 200, authenticated `/health/ready` 200, authenticated
persisted Todoist reads, and 401 for an invalid bearer. The heartbeat performs
one bounded read through the deployment-bound Shopping account and returns only
safe state. Do not use a provider mutation as readiness proof.
The maintained acceptance command performs those checks without printing the
token or item contents:

```bash
./scripts/accept-rest-candidate.sh /absolute/mode-0600/production.env VERSION /absolute/mode-0600/rest-token
```

Activate only the accepted numeric version; this is the step that creates or
updates the canonical DNS/custom-domain route:

```bash
./scripts/deploy-production.sh /absolute/mode-0600/production.env --activate-rest VERSION
```

Verify `https://lists.life-sqrd.com/health`,
`https://lists.life-sqrd.com/health/heartbeat`, authenticated readiness/list
reads, TLS, and the alias target. Roll back by selecting a previously accepted,
still-published version and rerunning the same gates:

```bash
./scripts/deploy-production.sh /absolute/mode-0600/production.env --rollback-rest PRIOR_VERSION
```

Alexa remains absent until a real private skill ID exists. Its candidate and
alias use the analogous `--activate-alexa` and `--rollback-alexa` operations.
Terraform never deploys automatically from CI. See
[ADR 0003](docs/decisions/0003-versioned-production-release.md).

## Alexa Developer Console

The detailed walkthrough is in [Alexa setup](docs/alexa-setup.md). In summary:

1. Create a **Custom** skill with locale `English (UK)`.
2. Use `household list` as the initial invocation name, or change
   `invocationName` in
   [`alexa/interaction-models/en-GB.json`](alexa/interaction-models/en-GB.json)
   before importing it if Amazon rejects the name.
3. Import the JSON model and build it.
4. Copy the skill ID into Terraform and `ALEXA_SKILL_ID`.
5. Deploy in `eu-west-1` and select the Terraform Alexa Lambda ARN as the
   default endpoint.
6. Enable development testing.
7. Test with the simulator and an Echo signed into the same developer account.

Terraform restricts Alexa invocation permission to the configured skill ID, and
the ASK SDK verifies that ID again in the application.

Example utterances:

```text
Alexa, ask Household List to add two bottles of sparkling water
Alexa, ask Household List what is on my list
Alexa, ask Household List to mark milk as bought
```

## REST API

`GET /health` is public liveness. `GET /health/heartbeat` is also public, but
performs one bounded Todoist task read using only the deployment-bound Shopping
account and returns safe `healthy` or `unhealthy` state. Protected Shopping routes resolve their Todoist
connection from the authenticated principal's verified or deployment-bound
`accountId`. The strong automation token is a deployment-bound service
principal and cannot choose a tenant. Task Lists and Todoist connection routes
require a verified Life2 JWT; automation receives `403` on those broader
project-management routes.

```text
Authorization: Bearer <REST_API_TOKEN>
```

Examples assume `LISTS_URL` and `LISTS_TOKEN` exist only in the current secure
shell environment:

```bash
curl "$LISTS_URL/health"

curl "$LISTS_URL/health/heartbeat"

curl "$LISTS_URL/health/ready" \
  -H "Authorization: Bearer $LISTS_TOKEN"

# The following connection response requires a Life2 JWT, not LISTS_TOKEN:
# {"status":"connected|not_connected","canManageConnection":false}
curl "$LISTS_URL/v1/todoist/connection" \
  -H "Authorization: Bearer $LIFE2_TOKEN"

curl "$LISTS_URL/v1/items" \
  -H "Authorization: Bearer $LISTS_TOKEN"

curl "$LISTS_URL/v1/items?status=completed" \
  -H "Authorization: Bearer $LISTS_TOKEN"

curl "$LISTS_URL/v1/items.pdf" \
  -H "Authorization: Bearer $LISTS_TOKEN" \
  --output shopping-list.pdf

curl -X POST "$LISTS_URL/v1/items" \
  -H "Authorization: Bearer $LISTS_TOKEN" \
  -H "Content-Type: application/json" \
  --data '{"content":"two bottles of sparkling water"}'

curl -X POST "$LISTS_URL/v1/items/ITEM_ID/complete" \
  -H "Authorization: Bearer $LISTS_TOKEN"

curl -X POST "$LISTS_URL/v1/items/ITEM_ID/reopen" \
  -H "Authorization: Bearer $LISTS_TOKEN"

```

The formal contract is [OpenAPI 3.1](openapi.yaml); narrative behavior and
status codes are in [the API guide](docs/api.md).

## Security model

- Todoist and REST tokens are loaded through the configured secret-provider
  adapter—AWS Secrets Manager in Lambda or read-only files in local Compose—and
  cached only inside the warm process.
- The tenant catalogue contains token references, never token values. It rejects
  malformed entries and duplicate `accountId` values before any tenant request.
- REST token comparison uses equal-length constant-time comparison.
- Life2 JWT verification pins HS256, issuer `life2.ralfe.me`, audience
  `account`, time claims, and non-empty `accountId`, subject, and email claims.
  The verified `accountId` exclusively selects the tenant catalogue entry; no
  request field can override it. The signing key is backend-only.
- `GET /v1/todoist/connection` reveals only `connected` or `not_connected` and
  `canManageConnection: false`. Authorization-start and disconnect requests are
  intentionally rejected because this release has no browser credential flow.
- `/health` reveals only process liveness. `/health/heartbeat` reveals only
  safe state after a bounded deployment-bound Todoist read; readiness remains
  authenticated.
- Workspace search is read-only, capped at 30 hits, and sends
  `Cache-Control: private, no-store` because task text can be sensitive.
- Alexa skill ID is restricted in Lambda IAM permission and checked by ASK SDK.
- Inputs and provider responses are validated; raw upstream errors and stack
  traces are never returned.
- Logs are structured JSON and contain correlation/operation/timing metadata,
  not tokens, full Alexa requests, or item content at normal log levels.
- Task Lists deletion requires explicit cascade acknowledgement. Project archive is held while Todoist lacks an atomic zero-open guard. Shopping removal and Clear Completed stay held.
- Neither Terraform nor repository files contain real secret values.

## Troubleshooting

- **Cold-start configuration error:** check all required environment variables
  and ensure the tenant catalogue/token references and Shopping project are valid.
- **Named project is absent:** initialization creates it once. If multiple exact
  name matches exist, remove the ambiguity or configure a stable project ID.
- **401 from this API:** verify the `Bearer` scheme and Life2 token claims/signature.
  A static automation token is intentionally `403` on Task Lists. The
  response intentionally gives no credential detail.
- **Todoist not connected:** the verified JWT `accountId` has no catalogue entry.
  Browser onboarding is unavailable; an operator must provision the catalogue
  and separate token secret through the protected deployment process.
- **Todoist authentication failure:** rotate/check the Todoist secret and IAM
  access; credentials are never printed.
- **Completed items absent:** confirm the completion occurred inside
  `COMPLETED_LOOKBACK_DAYS` (1–90) and that the Todoist plan exposes archive
  search.
- **Alexa request rejected:** ensure the Developer Console skill ID, Terraform
  `alexa_skill_id`, Lambda permission, and `ALEXA_SKILL_ID` all match exactly.
- **Alexa model rejects the invocation name:** choose an allowed two-word name,
  update the JSON `invocationName`, rebuild the model, and use that phrase.
- **Terraform archive error:** run `npm run build` before `plan` or `apply`.
- **Provider throttling/unavailability:** reads retry bounded transient
  failures. Mutating requests are deliberately not blindly retried because the
  current Todoist REST API does not document create idempotency.

## Known limitations and future work

- The deployed REST/AWS/Todoist boundary is verified for non-mutating health,
  authentication, readiness, and persisted reads. Alexa simulator/device and
  CI execution remain unverified.
- Completed reads and clearing cover only the configured rolling 1–90 day
  window.
- Reopening is exposed by REST but intentionally omitted from voice v1.
- Exact duplicate detection is a read-before-create policy and cannot eliminate
  every race between concurrent requests.
- Mutation retries are conservative to avoid duplicate/destructive ambiguity.
- Task Lists supports multiple Life2 accounts through the server-side catalogue,
  with one Todoist connection per `accountId`. It does not provide browser
  onboarding, disconnect, token refresh, or per-user (`sub`) connections.
- Static automation and Alexa are explicit deployment-bound service principals.
  Each resolves Shopping through the catalogue entry for its configured
  `accountId`; neither can submit or override an account identifier.
- `GET /v1/items.pdf` renders the current active Todoist items as a transient
  A4 PDF download. The service stores no generated file and the webapp exposes
  it through the Shopping page's **Print** button.

## Documentation map

Start at [docs/README.md](docs/README.md) for requirements, architecture, ADRs,
API/Alexa setup, implementation methodology, and the durable implementation
log. The source prompt is preserved unchanged under
`docs/implementation/prompts/`.

### 0.10.4 maintenance release

The checksum bridge accepts only the five reviewed legacy migration digests.
The EC2 patch path supports the retained0.10.3 baseline with byte-identical
migrations and requires the same restored backup, real tenant acceptance,
exact public revision and ingress rollback evidence. See the EC2 candidate runbook.

### 0.10.5 heartbeat contract correction

The public heartbeat returns exactly top-level `status` and `component` fields,
with HTTP 200 for healthy and 503 for unhealthy. It retains the bounded real
Todoist read and excludes the business-API data/meta envelope. The maintenance
release accepts the retained 0.10.4 baseline only with identical migration
checksums; backup/restore, two-tenant acceptance and ingress rollback gates remain
required. No UI or database schema changes are needed.

## Current account session enforcement

The deployed HTTP runtime verifies the normal Life2 signature and resolves every
user bearer against the fixed Auth `/api/session/resolve` endpoint before private
business routes. Current account membership/version must match and the account
role must be `ADMIN`; limited roles, stale/removed sessions and resolver outages
fail closed. `LIFE2_AUTH_BASE_URL` configures one trusted HTTP(S) origin (local
`http://auth-api:46137`; default production Auth origin). No cache or runtime bypass
is provided. Existing public metadata and explicitly verified OAuth/machine routes
keep their separate authentication. Offline library/domain constructors are narrow
test boundaries; deployed runtime entrypoints install the guard unconditionally.

The standalone vendored client is generated from Auth shared/account-access; its
SHA256 and runtime entrypoint are listed in the workspace `targets.json` and
`copies.sha256.json`. No user/domain tables or provider credentials are added.

## Profile Todoist management (local implementation)

Profile → Connections → Todoist → Manage accepts a write-only replacement API
token for an existing server-catalogued account, and confirms disconnection.
`PUT /v1/todoist/connection` accepts only `{apiToken, expectedVersion}`;
`DELETE` requires `X-Confirm-Destructive-Action: true` and the current numeric
`If-Match` version. Life2 session/account membership is checked first; automation
and email-agent credentials cannot manage the connection. GET never returns a
key. Saving encrypts the token and reports `saved_unverified`: it makes no
Todoist request and does not validate access or change provider data.

The optional `TODOIST_CONNECTION_KEY_SECRET_ARN` references a dedicated base64
32-byte AES-256-GCM key in the existing file/AWS secret backend. Migration006
adds only encrypted overrides, version and audit subject. No catalogue credentials
are copied or overwritten. A disconnect persists a null-ciphertext tombstone;
it suppresses catalogue fallback across restarts, preserves tasks/history and
clears any replacement token. It stops subsequent Life2 provider requests; it
does not revoke the provider token at Todoist or undo an in-flight request.

Optimistic versions reject stale Save/Disconnect with409. Reconnect requires a
new token; no automatic catalogue resurrection. The catalogue still owns Shopping
project identity. Replacement tokens must access that existing project; name-only
Shopping selection resolves an existing unique project and never creates one
with a replacement credential. An absent catalogue entry remains administrator
provisioned; this feature does not add OAuth onboarding or arbitrary project choice.

Every retained Todoist client resolves the current credential before each request
and retry. REST and Alexa deployments must share the same database/key when
management is activated; never roll out only one channel while expecting global
revocation. Existing deployments without the key remain read-only catalogue
management (`canManageConnection:false`). This task changes local development,
not the current production release or Alexa deployment.

Database-enabled releases always read connection overrides even if the management
key is removed: ciphertext becomes unavailable and tombstones still block the
catalogue credential. A missing key never restores an older token. Preserve the
dedicated key and migration006 rows for backup/restore. Do not roll back to a
legacy release that ignores overrides after a disconnect; retain a compatible
release or first apply an explicitly reviewed server-side catalogue revocation.
Never drop tombstones as routine rollback or cleanup.

An intentionally disconnected Todoist account disables its optional provider
read in public heartbeat checks; Loops database readiness is still required.
Connected-provider failures remain unhealthy. Container liveness uses `/health`,
so disconnection does not create a restart loop. Existing public heartbeat reads
for connected accounts are provider requests, distinct from provider-free setup
GET/Save operations; never claim zero global provider requests after relaunch.

## Calendar triage integration candidate

This 0.12.0 candidate preserves the qualified 0.11.0 release and adds optimistic
Loop versions, field-presence updates and an idempotent derived Calendar-event
reference. Calendar job discovery uses an owner-scoped literal query and an SQL
limit of at most five; ordinary interactive lists retain their existing contract.
See [Calendar concurrency and context](docs/calendar-loop-concurrency.md).
Source/disposable-database checks do not establish local activation, provider
acceptance or a production release.

The0.12.1 Calendar production candidate refreshes the exact existing Auth-qualified Node24.22.2/Bookworm image and APT2.6.2 pins. It retains the seven-migration/eight-table0.12 schema and exact0.12.0 recovery recognition. Actual image scanning/native acceptance is required; source pin changes alone are not a security or deployment pass.

The0.12.2 Calendar release tooling retains default two-genuine-tenant acceptance
and adds a separately explicit, original-authority-bound disposable sentinel
profile. Its narrower own-positive/foreign-namespace-negative evidence never
claims a second principal's current owning access; see the candidate runbook.
Normal authentication and owner filtering are unchanged.

The protected relationship-retention rehearsal renders an archive-paused
Compose preview without binding a host port. Both known Lists ports can
remain occupied by retained runtimes during the scratch-only operation.
The release receipt records that port selection remains a separate
cutover gate.

For the relationship successor, the protected operator runs
`deploy/ec2/relationship_cutover.py` from the exact root-owned installed copy
after the scratch receipt is verified. Supply the immutable successor and
current standby revisions and the existing Lists loopback port. Use
`--preflight` to validate the retained package, ingress, runtime and migration
ledger without changing the serving stack.

The cutover temporarily holds Lists ingress, drains database activity, and
stops both verified predecessor containers before applying the packaged
migration. It verifies the original relationship data and exact nine-migration
ledger, checks the successor with archive writes paused, enables writes,
restores the original ingress bytes, and verifies version and heartbeat. The
predecessor binaries may be selected only while the original seven-migration
ledger remains intact. After schema 009, the exact successor with relationship
writes paused is the supported rollback. Keep ingress on hold if the schema,
ownership or rollback selection is ambiguous. Production qualification uses
passive checks and does not create records.
