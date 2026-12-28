# REST API and Todoist Provider Contract

The formal Life2-facing contract is [`../openapi.yaml`](../openapi.yaml). This
guide explains operational semantics and the external Todoist assumptions
verified on 2026-07-31.

## REST behavior

- `GET /health` proves only Lambda/process liveness and is public.
- `GET /health/heartbeat` returns exactly `{status, component}` at the JSON root (no `data` or `meta` envelope). It is public and performs one bounded Todoist task read
  for a connected deployment-bound Shopping account; an intentionally disconnected
  account skips that optional provider read. Lists-owned database health is still required. It returns only `healthy` or
  `unhealthy` and never exposes the account, project, provider error, or token.
- `GET /health/ready` calls Todoist for the configured project and requires the
  REST bearer token or a verified Life2 JWT and resolves Shopping for that
  principal's account.
- `GET /v1/items?status=active|completed|all` defaults to `active`.
- `GET /v1/items.pdf` reads the current active items and returns a transient A4
  PDF attachment named `shopping-list.pdf`; the generated document is not stored.
- `POST /v1/items` returns `201` for a created task and `200` with
  `meta.alreadyExists=true` for an exact normalized active duplicate.
- `PATCH /v1/items/{itemId}` updates the content of one active task in the
  configured Shopping project. The item ID is first resolved from that active
  list, so a caller cannot use this route to edit another Todoist project.
- `DELETE /v1/items/{itemId}` returns409 `PROVIDER_RETENTION_REQUIRED` without resolving or changing the provider list.
- `POST /v1/items/{itemId}/complete` closes one task.
- `POST /v1/items/{itemId}/reopen` reopens one completed task.
- `DELETE /v1/items?status=completed` retains completed tasks and returns409
  `PROVIDER_RETENTION_REQUIRED` even with `X-Confirm-Destructive-Action: true`.
  A missing confirmation retains the existing400 response.
- `GET /v1/todoist/connection` returns tenant `connected|not_connected`,
  `canManageConnection`, and when management is configured a numeric `version`.
  Active catalogue credentials are `server_configured`; replacements are
  `saved_unverified`. Disconnected tombstones have no credential status.
- `PUT /v1/todoist/connection` accepts only `{apiToken, expectedVersion}` for an
  existing catalogued tenant. It encrypts without contacting Todoist and returns
  the new safe status/version. It never echoes the token or accepts account IDs.
- `DELETE /v1/todoist/connection` requires destructive confirmation and numeric
  current `If-Match`. It clears replacement ciphertext and stores a durable
  disconnection tombstone, preserving Todoist tasks and server catalogue secrets.
  Subsequent requests/retries cannot fall back to the old catalogue token.
- Stale Save/Disconnect returns409. Missing management configuration or unknown
  catalogue tenants return403; unauthenticated401; automation403. All management
  uses verified Life2 account membership. Key saving is not provider validation.
- `POST /v1/todoist/connection/authorizations` remains403: OAuth onboarding is
  unavailable. Replacement-token Shopping access keeps the server project ID or
  resolves an existing unique name without provider project creation.
- `GET|POST /v1/task-lists` lists the connected tenant's existing Todoist
  projects or creates a new Todoist project.
- `GET|POST /v1/task-lists/{listId}/tasks` lists or creates scoped tasks;
  `PATCH` and `/complete` provide edit and completion.
- `DELETE /v1/task-lists/{listId}/tasks/{taskId}` requires both
  `{"confirmed": true, "acknowledgeCascade": true}`. Warn the user before
  confirmation. Todoist deletes the exact task and all its subtasks, which
  may be irreversible. The subtask set may change before provider execution.
  Lists validates the project and task IDs with the acting tenant's
  connection and returns `200` with `data.deleted=true` after the native
  DELETE succeeds. Lists issues the DELETE once per confirmed request.
- `PUT /v1/task-lists/{listId}/tasks/order` requires an exact active-task ID
  permutation and sends one Todoist `item_reorder` sync command.
- `DELETE /v1/task-lists/{listId}` accepts `{"confirmed": true}` or the
  legacy `X-Confirm-Destructive-Action: true` header without a JSON body.
  Lists verifies active project scope, rejects Inbox and active subprojects,
  and checks all open pages, including open subtasks and recurring tasks.
  A second full open-task check detects tasks added during the initial read.
  Open tasks return `409 TODOIST_PROJECT_HAS_OPEN_TASKS`; active subprojects
  return `409 TODOIST_PROJECT_HAS_SUBPROJECTS`. Missing or repeated cursors,
  duplicated task/project IDs, unreadable data, or mismatched scope prevent
  archive. Even with zero observed open tasks, Lists returns
  `409 TODOIST_PROJECT_ARCHIVE_CONCURRENCY_UNVERIFIABLE`. Todoist has no
  atomic zero-open precondition and other clients can still write after the
  final check. Lists leaves the project and task history untouched.
- Clear Completed stays unavailable. Explicit completion and reopen keep their
  own routes. For an ambiguous mutation outcome, inspect the exact provider
  item/project state before retrying. REST logs retain request ID, operation
  and status without task text or credentials; native Todoist owns provider
  activity. [Todoist API](https://developer.todoist.com/api/v1/).
- `GET /v1/loops?status=open|closed|all` defaults to open and lists only the
  verified JWT tenant's Lists-owned records. `GET /v1/loops/{loopId}` reads one
  such record. Migration `005_loop_asset_references.sql` widens only the existing
  record-kind constraint; source Assets remain Master Data-owned.
- `POST /v1/loops` creates a Loop from `title`, required `outcome`, optional
  `description`, `dueDate`, `priority` (`high|medium|low`, default `medium`),
  and typed `relatedRecords` (`task|appointment|email|document|entity|asset|other`).
  `PATCH /v1/loops/{loopId}` updates an open Loop without copying any referenced
  record. Migration `005_loop_asset_references.sql` widens only the existing
  record-kind constraint; source Assets remain Master Data-owned.
- `POST /v1/loops/{loopId}/close` accepts only `{ "confirmed": true }`; it
  records the verified JWT subject and close time after the caller confirms the
  outcome happened. Static automation receives `403` on every Loop route.
- `GET /v1/loops/{loopId}/comments` returns `{data: LoopComment[], meta}` in
  append order. `POST` on the same route accepts only `{content}` with 1–4000
  trimmed characters and returns the persisted comment with HTTP `201`.
  A comment contains `id`, `loopId`, `content`, `authorSub`, optional
  `authorEmail`, and ISO `createdAt`. Subject and email derive from the verified
  Life2 principal; caller-supplied identity fields are rejected with `400`.
  Other tenants and missing Loops receive `404`. Closed Loops remain readable,
  but appending returns `409 LOOP_CLOSED`. Comments are Lists-owned, append-only
  PostgreSQL records; they do not add Todoist comments or change source records.
- `GET /v1/loops/{loopId}/related-records/archive` returns the owned Loop version and
  its currently archived references with `kind`, `recordId`, original `label` and
  `archivedAt`. Unlinking through the existing `PATCH` retains the exact link and
  keeps it out of ordinary Loop reads. To restore it, submit the current active
  reference list plus the selected archived link in a `PATCH` with the observed
  `expectedVersion`. Restore on a closed Loop is rejected. Existing Calendar
  receipt replay never restores an unlinked reference. A new Calendar append
  operation for an archived link also requires explicit restore in the Loop.
  Re-running a seed skips its archived links and can still add different links.
- `GET|POST /v1/tags` searches the authenticated tenant's separate Lists tag
  catalogue or idempotently creates/returns a normalized tag. Query supports
  bounded `query`, `limit` (1-100) and `offset` (0-100000).
- `GET|POST|DELETE /v1/loops/{loopId}/tags` reads or changes a tenant-owned
  assignment. Active reads return `{id,name,version}`. `GET ?view=archived` returns
  archived assignments with `archivedAt`. Archive with `DELETE ?tagId=ID&expectedVersion=N`.
  Restore explicitly with `POST {tagId,expectedVersion:N}` using the archive
  version. `POST {tagId}` creates or reuses an active assignment. It rejects a
  previously archived assignment until its exact version is supplied for restore.
  Mutations return the current active assignments. A stale version returns409.
- The same `/tags` subresource is available at
  `/v1/task-lists/{listId}/tasks/{taskId}/tags` and `/v1/items/{itemId}/tags`.
  Existing list and item access checks apply. The mutations change only a Lists-owned
  tag link. Tag catalogue rows and the exact Todoist task or item are preserved.
- With `LISTS_RELATIONSHIP_ARCHIVE_WRITES=false` or unset, this same schema-aware
  image keeps active and archive reads, new attaches and unrelated writes. Archive
  and restore return503. Deploying a pre-archive image after migrations 008–009
  would read archived links as active. Roll back within the schema-aware image with
  archive writes paused and keep the verified backup as a separate recovery source.
- `GET /v1/tags/{tagId}/loops|tasks|items` returns only the requested entity
  type, hydrates current labels from the authoritative provider/service, and
  supports bounded `limit`/`offset`; Loops accept an explicit `status` filter.
  Stale provider references are omitted. No provider labels/completion state
  are changed, and Finance tagging remains a separate catalogue.
- `POST /api/v1/search` accepts a 2-120 character `query` and `limit` from
  1-30, searches visible list names and active task content, and returns the
  normalized provider contract `{items}` for the workspace-search BFF. This
  read-only route requires a Life2 JWT and is deliberately outside the standard
  success envelope so all search providers share one fan-out contract.

Nested mutations verify task-to-project scope through the Todoist connection
selected only by the verified Life2 JWT `accountId`. Automation authentication
is forbidden for connection, Task Lists, and Loop routes. `/v1/items*` resolves
Shopping through either the verified JWT account or the automation token's
deployment-bound account; neither request surface accepts a caller-selected
tenant identifier.

All routes other than `/health`, `/health/heartbeat`, and `/version` require
`Authorization: Bearer <token>`. JWT verification
pins `HS256`, issuer `life2.ralfe.me`, audience `account`, expiry/time claims,
and non-empty `accountId`, `sub`, and `email`. For Task Lists, `accountId`
selects one catalogue entry containing a token-secret reference; the referenced
Todoist token is loaded separately and never returned. JSON
responses use `data`/`meta` or `error`/`meta` envelopes with a correlation
request ID. The successful PDF route instead returns `application/pdf` with a
download content disposition; its errors retain the standard JSON envelope.
Workspace search is the documented exception: successful responses use the
cross-service `{items}` provider contract and include `Cache-Control: private,
no-store`.

## Todoist provider contract

The implementation was checked against the
[official Todoist API v1 reference](https://developer.todoist.com/api/v1/) on
2026-12-26:

- base URL: `https://api.todoist.com/api/v1`;
- authentication: `Authorization: Bearer <token>`;
- task-list discovery: cursor-paginated `GET /projects`; each returned Todoist
  project is a Life2 `TaskList`, ordered by provider `child_order`;
- task-list creation: `POST /projects`;
- task-list archival: the provider exposes `POST /projects/{project_id}/archive`; Lists never calls it while the provider lacks an atomic zero-open precondition.
- active project tasks: `GET /tasks?project_id=...`, cursor-paginated as
  `results` plus `next_cursor`;
- task creation: `POST /tasks` with `content` and `project_id`;
- completion: `POST /tasks/{task_id}/close`;
- reopening: `POST /tasks/{task_id}/reopen`;
- deletion: `DELETE /tasks/{task_id}`;
- completed history:
  `GET /tasks/completed/by_completion_date`, cursor-paginated as `items` plus
  `next_cursor`, with `since`/`until` intervals no longer than three months;
- project-name resolution: `GET /projects/search`, followed by an exact
  case-insensitive match enforced by this service; and
- project creation: `POST /projects` with the configured `name`, returning the
  created project. Initialization calls this mutation only when the exact-name
  search returns zero projects and refuses to choose when more than one matches.

The current task-creation schema says content must be non-empty but does not
publish a maximum. This service chooses 500 Unicode code points as a
conservative, documented product-aligned limit; it never truncates.

Ordinary REST rate-limit quantities are not published. Reads retry only
`429`, `500`, `502`, `503`, and `504`, with bounded exponential backoff,
jitter, and `Retry-After` support. Permanent `400`/`401`/`403`/`404` failures
are not retried. Mutations are not blindly retried because the current REST
task-creation contract does not document an idempotency key; an ambiguous
network failure could otherwise create a duplicate or hide a completed delete.
Project provisioning follows the same no-blind-retry rule.

## Completed-history limitation

`COMPLETED_LOOKBACK_DAYS` defaults to 90 and accepts 1–90. Therefore
`status=completed`, `status=all`, reopen discovery by clients, and clear
completed cover only that rolling window. Archive access can also depend on the
Todoist account plan. These constraints are reported as limitations, never as
an empty-list success for history outside the supported window.

## Stable error codes

The implementation can return:

- `AUTHENTICATION_REQUIRED`
- `AUTHORIZATION_FORBIDDEN`
- `TODOIST_NOT_CONNECTED`
- `VALIDATION_ERROR`
- `TASK_LIST_NOT_FOUND`
- `TASK_NOT_FOUND`
- `ITEM_NOT_FOUND`
- `AMBIGUOUS_ITEM`
- `DESTRUCTIVE_ACTION_NOT_CONFIRMED`
- `ROUTE_NOT_FOUND`
- `UPSTREAM_AUTHENTICATION_FAILED`
- `UPSTREAM_RATE_LIMITED`
- `UPSTREAM_UNAVAILABLE`
- `INTERNAL_ERROR`

Provider bodies, tokens, and stack traces are not returned.

## Task priority projection

Task read/create/update responses expose optional integer `priority` from 1
(highest) through 4 (lowest). The [official Todoist API v1](https://developer.todoist.com/api/v1/)
uses 1 normal through 4 urgent, so Lists maps each present value to `5 - priority`.
Missing provider values remain omitted; invalid present values reject as a
malformed upstream response. This applies to active and completed task mapping.
Provider create/update payloads remain unchanged; no priority mutation is added.

## Email-agent dispatch

`POST /v1/task-lists/{listId}/tasks` accepts an optional UUID `Idempotency-Key`.
`POST /v1/task-lists/{listId}/tasks/{taskId}/comments` accepts exactly
`{"content":"feedback"}` (1 to 15000 characters), returning HTTP 201 with
`data: {id, taskId, content}`. Both require the verified Life2 tenant principal;
Shopping automation is forbidden. Lists verifies the task belongs to the list
before comment creation. The tenant credential and provider data never leave Lists.

The UUID is forwarded as Todoist `X-Request-Id`; malformed keys return 400.
Provider mutations are not automatically retried within a request. The agent
must retain its durable action UUID and identical payload for retry. This change
adds no Lists database table and does not provide durable replay ownership for
completion calls. Provider comments remain the system of record.

Current primary contract sources: [Doist SDK comments](https://github.com/Doist/todoist-api-python/blob/main/todoist_api_python/api.py)
and [Doist SDK request-id header](https://github.com/Doist/todoist-api-python/blob/main/todoist_api_python/_core/http_requests.py).

Email delegations with `applicationId=life2-email-agents` additionally require
`life2:task-dispatch`. They may only list Task Lists, read list tasks, create tasks,
add comments, or complete tasks. Shopping, tags, list creation/deletion and task
edit/deletion are denied even when the signature and tenant are valid.

## Task List sections (0.13.0)

`GET /v1/task-lists/{listId}/sections` requires the existing Life2 tenant principal.
The tenant-selected provider token first resolves the exact project, then reads
all active sections using Todoist `GET /sections?project_id={listId}&limit=200`
and `next_cursor` pagination. Responses use the normal `data`/`meta` envelope:
`data` is an array of `{id: string, listId: string, name: string}`. Empty sections
are `[]`; provider denial/unavailability remains an error. Ordering uses current
provider `order_key`, with legacy `section_order` support. This contract was
checked against the [official Todoist API v1 reference](https://developer.todoist.com/api/v1/)
on 24 December 2026. No provider mutation or new credential scope is introduced.

`GET /v1/task-lists/{listId}/tasks?status=active&sectionId={sectionId}` optionally
restricts active/completed/all task reads. Blank or temporary IDs return400.
An absent or different-project section returns404 `TASK_SECTION_NOT_FOUND` before
loading tasks. The provider collection must belong to the requested project;
mismatched provider section/project data fails closed. Tasks expose optional
`sectionId`; tasks outside a section omit it. Filtering intersects current task
section membership with the requested status, retaining normalized priorities.
Clients can further intersect the result with their existing priority filter.
Omitting `sectionId` preserves the old response semantics and all-section default.
No section/task copy, layout storage, or database migration is added. Dashboard
configuration remains Webapp BFF-owned. Automation credentials remain forbidden;
Email agents' fixed task-dispatch scope does not gain section discovery.
