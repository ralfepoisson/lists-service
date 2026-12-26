import { randomUUID } from 'node:crypto';

import type {
  TaskComment,
  TaskListRepository,
  TaskPosition,
  TaskStatus
} from '../../application/ports/TaskListRepository.js';
import {
  TaskListNotFoundError,
  TaskNotFoundError,
  TaskSectionNotFoundError,
  TodoistProjectArchiveConcurrencyError,
  TodoistProjectOpenTasksError,
  TodoistProjectSubprojectsError,
  UpstreamError,
  ValidationError
} from '../../domain/errors.js';
import type { TaskListSection } from '../../domain/TaskListSection.js';
import { TaskList } from '../../domain/TaskList.js';
import { TaskListTask } from '../../domain/TaskListTask.js';
import type { Clock } from './TodoistShoppingListRepository.js';
import { SystemClock } from './TodoistShoppingListRepository.js';
import type { TodoistClient } from './TodoistClient.js';

interface TodoistProject {
  readonly id: string;
  readonly name: string;
  readonly child_order: number;
  readonly inbox_project: boolean;
}

interface TodoistSection {
  readonly id: string;
  readonly project_id: string;
  readonly name: string;
  readonly order_key?: string;
  readonly section_order?: number;
}

interface TodoistTask {
  readonly id: string;
  readonly project_id: string;
  readonly section_id: string | null;
  readonly content: string;
  readonly child_order: number;
  readonly priority?: number;
}

export class TodoistTaskListRepository implements TaskListRepository {
  constructor(
    private readonly client: TodoistClient,
    private readonly completedLookbackDays: number,
    private readonly clock: Clock = new SystemClock(),
    private readonly uuidFactory: () => string = randomUUID
  ) {}

  async listTaskLists(): Promise<TaskList[]> {
    const projects = await this.collectPages<TodoistProject>(
      '/projects',
      { limit: '200' },
      (value) => this.parseProject(value)
    );
    return projects
      .sort((left, right) => left.child_order - right.child_order)
      .map((project) => new TaskList(project.id, project.name));
  }

  async createTaskList(name: string): Promise<TaskList> {
    const project = this.parseProject(await this.client.post('/projects', { name }));
    return new TaskList(project.id, project.name);
  }

  async archiveTaskList(listId: string): Promise<void> {
    const project = await this.requireList(listId);
    if (project.inbox_project) {
      throw new ValidationError('The Todoist Inbox cannot be archived.');
    }
    const activeProjects = await this.collectPages(
      '/projects',
      { limit: '200' },
      (value) => this.parseProjectHierarchy(value),
      'results',
      true
    );
    if (!activeProjects.some((candidate) => candidate.id === listId)) {
      throw new TaskListNotFoundError();
    }
    if (activeProjects.some((candidate) => candidate.parentId === listId)) {
      throw new TodoistProjectSubprojectsError();
    }
    // A second authoritative sweep catches tasks that appeared during the first.
    // The provider must enforce the zero-open condition at the time of any archive.
    for (let verification = 0; verification < 2; verification += 1) {
      const openTasks = await this.listActiveTasks(listId, true);
      if (openTasks.length > 0) throw new TodoistProjectOpenTasksError(openTasks.length);
    }
    throw new TodoistProjectArchiveConcurrencyError();
  }

  async listSections(listId: string): Promise<TaskListSection[]> {
    await this.requireList(listId);
    return this.readSections(listId);
  }

  private async readSections(listId: string): Promise<TaskListSection[]> {
    const sections = await this.collectPages<TodoistSection>(
      '/sections',
      { project_id: listId, limit: '200' },
      (value) => this.parseSection(value)
    );
    if (sections.some((section) => section.project_id !== listId)) throw this.malformedResponse();
    return sections
      .sort((left, right) => {
        if (left.order_key !== undefined && right.order_key !== undefined) {
          return left.order_key < right.order_key ? -1 : left.order_key > right.order_key ? 1 : 0;
        }
        return (left.section_order ?? 0) - (right.section_order ?? 0);
      })
      .map((section) => ({ id: section.id, listId, name: section.name }));
  }

  async listTasks(listId: string, status: TaskStatus, sectionId?: string): Promise<TaskListTask[]> {
    await this.requireList(listId);
    if (
      sectionId !== undefined &&
      !(await this.readSections(listId)).some((section) => section.id === sectionId)
    ) {
      throw new TaskSectionNotFoundError();
    }
    let tasks: TaskListTask[];
    if (status === 'active') tasks = await this.listActiveTasks(listId);
    else if (status === 'completed') tasks = await this.listCompletedTasks(listId);
    else {
      const [active, completed] = await Promise.all([
        this.listActiveTasks(listId),
        this.listCompletedTasks(listId)
      ]);
      tasks = [...active, ...completed];
    }
    return sectionId === undefined ? tasks : tasks.filter((task) => task.sectionId === sectionId);
  }

  async createTask(
    listId: string,
    content: string,
    idempotencyKey?: string
  ): Promise<TaskListTask> {
    await this.requireList(listId);
    const payload = await this.client.post(
      '/tasks',
      {
        content,
        project_id: listId
      },
      idempotencyKey
    );
    return this.mapTask(this.parseTask(payload), false, listId);
  }

  async createComment(
    listId: string,
    taskId: string,
    content: string,
    idempotencyKey?: string
  ): Promise<TaskComment> {
    await this.requireTask(listId, taskId);
    const payload = await this.client.post(
      '/comments',
      { task_id: taskId, content },
      idempotencyKey
    );
    if (
      !this.isRecord(payload) ||
      typeof payload['id'] !== 'string' ||
      !payload['id'] ||
      payload['task_id'] !== taskId ||
      typeof payload['content'] !== 'string'
    ) {
      throw this.malformedResponse();
    }
    return { id: payload['id'], taskId, content: payload['content'] };
  }

  async updateTask(listId: string, taskId: string, content: string): Promise<TaskListTask> {
    await this.requireTask(listId, taskId);
    const payload = await this.client.post(`/tasks/${encodeURIComponent(taskId)}`, { content });
    return this.mapTask(this.parseTask(payload), false, listId);
  }

  async deleteTask(listId: string, taskId: string): Promise<void> {
    await this.requireTask(listId, taskId);
    await this.client.delete(`/tasks/${encodeURIComponent(taskId)}`);
  }

  async completeTask(listId: string, taskId: string): Promise<void> {
    await this.requireTask(listId, taskId);
    await this.client.post(`/tasks/${encodeURIComponent(taskId)}/close`);
  }

  async reorderTasks(listId: string, orderedTasks: readonly TaskPosition[]): Promise<void> {
    await this.requireList(listId);
    const activeTasks = await this.listActiveTasks(listId);
    const activeIds = new Set(activeTasks.map((task) => task.id));
    if (
      activeIds.size !== orderedTasks.length ||
      orderedTasks.some((task) => !activeIds.has(task.id))
    ) {
      throw new ValidationError('Reorder tasks must exactly match the active list tasks.');
    }
    const commandId = this.uuidFactory();
    const payload = await this.client.postForm('/sync', {
      commands: JSON.stringify([
        {
          type: 'item_reorder',
          uuid: commandId,
          args: {
            items: orderedTasks.map((task) => ({
              id: task.id,
              child_order: task.position
            }))
          }
        }
      ])
    });
    if (!this.isRecord(payload) || !this.isRecord(payload['sync_status'])) {
      throw this.malformedResponse();
    }
    if (payload['sync_status'][commandId] !== 'ok') {
      throw new UpstreamError('UPSTREAM_UNAVAILABLE', 'Todoist rejected the task reorder.');
    }
  }

  private async requireList(listId: string): Promise<TodoistProject> {
    let project: TodoistProject;
    try {
      project = this.parseProject(
        await this.client.get(`/projects/${encodeURIComponent(listId)}`, {})
      );
    } catch (error: unknown) {
      if (error instanceof TaskListNotFoundError) throw error;
      if (this.isNotFound(error)) throw new TaskListNotFoundError();
      throw error;
    }
    if (project.id !== listId) throw new TaskListNotFoundError();
    return project;
  }

  private async requireTask(listId: string, taskId: string): Promise<TodoistTask> {
    await this.requireList(listId);
    let task: TodoistTask;
    try {
      task = this.parseTask(await this.client.get(`/tasks/${encodeURIComponent(taskId)}`, {}));
    } catch (error: unknown) {
      if (this.isNotFound(error)) throw new TaskNotFoundError();
      throw error;
    }
    if (task.id !== taskId || task.project_id !== listId) {
      throw new TaskNotFoundError();
    }
    return task;
  }

  private async listActiveTasks(listId: string, requireComplete = false): Promise<TaskListTask[]> {
    const tasks = await this.collectPages<TodoistTask>(
      '/tasks',
      { project_id: listId, limit: '200' },
      (value) => this.parseTask(value),
      'results',
      requireComplete
    );
    return tasks
      .map((task) => this.mapTask(task, false, listId))
      .sort((left, right) => left.position - right.position);
  }

  private async listCompletedTasks(listId: string): Promise<TaskListTask[]> {
    const until = this.clock.now();
    const since = new Date(until);
    since.setUTCDate(since.getUTCDate() - this.completedLookbackDays);
    const tasks = await this.collectPages<TodoistTask>(
      '/tasks/completed/by_completion_date',
      {
        project_id: listId,
        since: since.toISOString(),
        until: until.toISOString(),
        limit: '200'
      },
      (value) => this.parseTask(value),
      'items'
    );
    return tasks
      .map((task) => this.mapTask(task, true, listId))
      .sort((left, right) => left.position - right.position);
  }

  private async collectPages<T extends { readonly id: string }>(
    path: string,
    baseQuery: Readonly<Record<string, string>>,
    parser: (value: unknown) => T,
    collectionProperty: 'items' | 'results' = 'results',
    requireComplete = false
  ): Promise<T[]> {
    const collected: T[] = [];
    const seenCursors = new Set<string>();
    const seenIds = new Set<string>();
    let cursor: string | undefined;
    do {
      const payload = await this.client.get(path, {
        ...baseQuery,
        ...(cursor === undefined ? {} : { cursor })
      });
      if (!this.isRecord(payload) || !Array.isArray(payload[collectionProperty])) {
        throw this.malformedResponse();
      }
      for (const raw of payload[collectionProperty]) {
        const item = parser(raw);
        if (requireComplete && (!item.id || seenIds.has(item.id))) {
          throw this.malformedResponse();
        }
        seenIds.add(item.id);
        collected.push(item);
      }
      const nextCursor = payload['next_cursor'];
      if (
        nextCursor !== null &&
        typeof nextCursor !== 'string' &&
        (requireComplete || nextCursor !== undefined)
      ) {
        throw this.malformedResponse();
      }
      if (typeof nextCursor === 'string') {
        if (!nextCursor || seenCursors.has(nextCursor)) throw this.malformedResponse();
        seenCursors.add(nextCursor);
      }
      cursor = nextCursor ?? undefined;
    } while (cursor !== undefined);
    return collected;
  }

  private parseProjectHierarchy(value: unknown): { id: string; parentId: string | null } {
    if (
      !this.isRecord(value) ||
      typeof value['id'] !== 'string' ||
      (value['parent_id'] !== null && typeof value['parent_id'] !== 'string')
    ) {
      throw this.malformedResponse();
    }
    return { id: value['id'], parentId: value['parent_id'] };
  }

  private parseProject(value: unknown): TodoistProject {
    if (
      !this.isRecord(value) ||
      typeof value['id'] !== 'string' ||
      typeof value['name'] !== 'string' ||
      typeof value['child_order'] !== 'number' ||
      !Number.isInteger(value['child_order']) ||
      typeof value['inbox_project'] !== 'boolean'
    ) {
      throw this.malformedResponse();
    }
    return {
      id: value['id'],
      name: value['name'],
      child_order: value['child_order'],
      inbox_project: value['inbox_project']
    };
  }

  private parseSection(value: unknown): TodoistSection {
    if (
      !this.isRecord(value) ||
      typeof value['id'] !== 'string' ||
      !value['id'] ||
      typeof value['project_id'] !== 'string' ||
      typeof value['name'] !== 'string' ||
      (value['order_key'] !== undefined && typeof value['order_key'] !== 'string') ||
      (value['section_order'] !== undefined && !Number.isInteger(value['section_order']))
    ) {
      throw this.malformedResponse();
    }
    return {
      id: value['id'],
      project_id: value['project_id'],
      name: value['name'],
      ...(typeof value['order_key'] === 'string' ? { order_key: value['order_key'] } : {}),
      ...(typeof value['section_order'] === 'number'
        ? { section_order: value['section_order'] }
        : {})
    };
  }

  private parseTask(value: unknown): TodoistTask {
    if (
      !this.isRecord(value) ||
      typeof value['id'] !== 'string' ||
      typeof value['project_id'] !== 'string' ||
      (value['section_id'] !== null && typeof value['section_id'] !== 'string') ||
      typeof value['content'] !== 'string' ||
      typeof value['child_order'] !== 'number' ||
      !Number.isInteger(value['child_order']) ||
      (value['priority'] !== undefined &&
        (typeof value['priority'] !== 'number' ||
          !Number.isInteger(value['priority']) ||
          value['priority'] < 1 ||
          value['priority'] > 4))
    ) {
      throw this.malformedResponse();
    }
    return {
      id: value['id'],
      project_id: value['project_id'],
      section_id: value['section_id'],
      content: value['content'],
      child_order: value['child_order'],
      ...(value['priority'] === undefined ? {} : { priority: value['priority'] })
    };
  }

  private mapTask(task: TodoistTask, isCompleted: boolean, listId: string): TaskListTask {
    if (task.project_id !== listId) {
      throw new TaskNotFoundError();
    }
    return new TaskListTask(
      task.id,
      listId,
      task.content,
      isCompleted,
      task.child_order,
      task.priority === undefined ? undefined : 5 - task.priority,
      task.section_id || undefined
    );
  }

  private isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
  }

  private isNotFound(error: unknown): boolean {
    return error instanceof Error && 'httpStatus' in error && error.httpStatus === 404;
  }

  private malformedResponse(): UpstreamError {
    return new UpstreamError('UPSTREAM_UNAVAILABLE', 'Todoist returned a malformed response.');
  }
}
