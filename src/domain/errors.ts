export type ApplicationErrorCode =
  | 'AMBIGUOUS_ITEM'
  | 'AUTHENTICATION_REQUIRED'
  | 'CONFIGURATION_ERROR'
  | 'DESTRUCTIVE_ACTION_NOT_CONFIRMED'
  | 'ITEM_NOT_FOUND'
  | 'LOOP_NOT_FOUND'
  | 'LOOP_CLOSED'
  | 'LOOP_VERSION_CONFLICT'
  | 'TAG_ASSIGNMENT_CONFLICT'
  | 'PACKING_TEMPLATE_NOT_FOUND'
  | 'PACKING_TRIP_NOT_FOUND'
  | 'PACKING_TRIP_ITEM_NOT_FOUND'
  | 'PACKING_CREATION_CONFLICT'
  | 'PACKING_REVISION_CONFLICT'
  | 'TASK_LIST_NOT_FOUND'
  | 'TASK_NOT_FOUND'
  | 'TASK_SECTION_NOT_FOUND'
  | 'TODOIST_NOT_CONNECTED'
  | 'AUTHORIZATION_FORBIDDEN'
  | 'PROVIDER_RETENTION_REQUIRED'
  | 'RELATIONSHIP_WRITES_PAUSED'
  | 'ROUTE_NOT_FOUND'
  | 'UPSTREAM_AUTHENTICATION_FAILED'
  | 'UPSTREAM_RATE_LIMITED'
  | 'UPSTREAM_UNAVAILABLE'
  | 'VALIDATION_ERROR';

export class ApplicationError extends Error {
  constructor(
    readonly code: ApplicationErrorCode,
    message: string,
    readonly httpStatus: number
  ) {
    super(message);
    this.name = new.target.name;
  }
}

export class ValidationError extends ApplicationError {
  constructor(message: string) {
    super('VALIDATION_ERROR', message, 400);
  }
}

export class ItemNotFoundError extends ApplicationError {
  constructor() {
    super('ITEM_NOT_FOUND', 'The requested shopping-list item was not found.', 404);
  }
}

export class LoopNotFoundError extends ApplicationError {
  constructor() {
    super('LOOP_NOT_FOUND', 'The requested loop was not found.', 404);
  }
}

export class LoopClosedError extends ApplicationError {
  constructor() {
    super('LOOP_CLOSED', 'Closed loops cannot receive new comments.', 409);
  }
}

export class LoopVersionConflictError extends ApplicationError {
  constructor(message = 'Loop changed; reload before replacing references.') {
    super('LOOP_VERSION_CONFLICT', message, 409);
  }
}

export class TagAssignmentConflictError extends ApplicationError {
  constructor(message = 'Tag assignment changed; reload before archiving or restoring it.') {
    super('TAG_ASSIGNMENT_CONFLICT', message, 409);
  }
}

export class TaskListNotFoundError extends ApplicationError {
  constructor() {
    super('TASK_LIST_NOT_FOUND', 'The requested task list was not found.', 404);
  }
}

export class TaskSectionNotFoundError extends ApplicationError {
  constructor() {
    super('TASK_SECTION_NOT_FOUND', 'The selected section is unavailable in this task list.', 404);
  }
}

export class TaskNotFoundError extends ApplicationError {
  constructor() {
    super('TASK_NOT_FOUND', 'The requested task was not found in that task list.', 404);
  }
}

export class TodoistNotConnectedError extends ApplicationError {
  constructor() {
    super('TODOIST_NOT_CONNECTED', 'Connect a Todoist account before using Task Lists.', 409);
  }
}

export class AuthorizationForbiddenError extends ApplicationError {
  constructor(message = 'This credential cannot access the requested tenant resource.') {
    super('AUTHORIZATION_FORBIDDEN', message, 403);
  }
}

export class AmbiguousItemError extends ApplicationError {
  constructor(readonly candidateNames: string[]) {
    super('AMBIGUOUS_ITEM', 'Several shopping-list items match. Please be more specific.', 409);
  }
}

export class DestructiveActionNotConfirmedError extends ApplicationError {
  constructor() {
    super(
      'DESTRUCTIVE_ACTION_NOT_CONFIRMED',
      'The destructive action requires explicit confirmation.',
      400
    );
  }
}

export class ConfigurationError extends ApplicationError {
  constructor(message: string) {
    super('CONFIGURATION_ERROR', message, 500);
  }
}

export class ProviderRetentionRequiredError extends ApplicationError {
  constructor(message = 'Todoist task deletion cannot be recovered. The task was retained.') {
    super('PROVIDER_RETENTION_REQUIRED', message, 409);
  }
}

export class RelationshipWritesPausedError extends ApplicationError {
  constructor() {
    super('RELATIONSHIP_WRITES_PAUSED', 'Relationship archive and restore are paused.', 503);
  }
}

export class RouteNotFoundError extends ApplicationError {
  constructor() {
    super('ROUTE_NOT_FOUND', 'The requested route was not found.', 404);
  }
}

export class UpstreamError extends ApplicationError {
  constructor(
    code: 'UPSTREAM_AUTHENTICATION_FAILED' | 'UPSTREAM_RATE_LIMITED' | 'UPSTREAM_UNAVAILABLE',
    message: string,
    readonly upstreamStatus?: number
  ) {
    super(code, message, code === 'UPSTREAM_RATE_LIMITED' ? 503 : 502);
  }
}

export class PackingTemplateUnavailableError extends ApplicationError {
  constructor() {
    super('PACKING_TEMPLATE_NOT_FOUND', 'The requested packing template was not found.', 404);
  }
}

export class PackingCreationConflictError extends ApplicationError {
  constructor() {
    super(
      'PACKING_CREATION_CONFLICT',
      'This creation key is bound to another packing trip request.',
      409
    );
  }
}

export class PackingRevisionConflictError extends ApplicationError {
  constructor() {
    super(
      'PACKING_REVISION_CONFLICT',
      'The packing list changed. Reload it before applying your edit.',
      409
    );
  }
}

export class PackingTripUnavailableError extends ApplicationError {
  constructor() {
    super('PACKING_TRIP_NOT_FOUND', 'The requested packing trip was not found.', 404);
  }
}

export class PackingTripItemNotFoundError extends ApplicationError {
  constructor() {
    super('PACKING_TRIP_ITEM_NOT_FOUND', 'The requested packing trip item was not found.', 404);
  }
}
