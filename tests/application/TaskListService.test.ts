import { describe, expect, it } from 'vitest';

import { TaskListService } from '../../src/application/TaskListService.js';
import type {
  TaskListRepository,
  TaskStatus
} from '../../src/application/ports/TaskListRepository.js';
import {
  DestructiveActionNotConfirmedError,
  TodoistProjectArchiveConcurrencyError,
  TodoistProjectOpenTasksError,
  ValidationError
} from '../../src/domain/errors.js';
import { TaskList } from '../../src/domain/TaskList.js';
import { TaskListTask } from '../../src/domain/TaskListTask.js';

class InMemoryTaskListRepository implements TaskListRepository {
  readonly completedIds: string[] = [];
  readonly deletedIds: string[] = [];
  readonly archivedIds: string[] = [];
  readonly reordered: Array<{ id: string; position: number }> = [];

  constructor(
    readonly lists: TaskList[] = [new TaskList('list-1', 'Home')],
    readonly tasks: TaskListTask[] = [
      new TaskListTask('task-1', 'list-1', 'First', false, 1),
      new TaskListTask('task-2', 'list-1', 'Second', false, 2),
      new TaskListTask('task-3', 'list-1', 'Done', true, 3)
    ]
  ) {}

  async listTaskLists(): Promise<TaskList[]> {
    return [...this.lists];
  }

  async createTaskList(name: string): Promise<TaskList> {
    const list = new TaskList(`list-${this.lists.length + 1}`, name);
    this.lists.push(list);
    return list;
  }

  async archiveTaskList(listId: string): Promise<void> {
    const open = await this.listTasks(listId, 'active');
    if (open.length > 0) throw new TodoistProjectOpenTasksError(open.length);
    throw new TodoistProjectArchiveConcurrencyError();
  }

  async listSections(listId: string): Promise<Array<{ id: string; listId: string; name: string }>> {
    return listId === 'list-1' ? [{ id: 'waiting', listId, name: 'Waiting' }] : [];
  }

  async listTasks(listId: string, status: TaskStatus): Promise<TaskListTask[]> {
    return this.tasks.filter(
      (task) =>
        task.listId === listId &&
        (status === 'all' || task.isCompleted === (status === 'completed'))
    );
  }

  async createTask(listId: string, content: string): Promise<TaskListTask> {
    const task = new TaskListTask(
      `task-${this.tasks.length + 1}`,
      listId,
      content,
      false,
      this.tasks.length + 1
    );
    this.tasks.push(task);
    return task;
  }

  async createComment(
    _listId: string,
    taskId: string,
    content: string
  ): Promise<{ id: string; taskId: string; content: string }> {
    return { id: 'comment-1', taskId, content };
  }

  async updateTask(listId: string, taskId: string, content: string): Promise<TaskListTask> {
    return new TaskListTask(taskId, listId, content, false, 1);
  }

  async deleteTask(_listId: string, taskId: string): Promise<void> {
    this.deletedIds.push(taskId);
  }

  async completeTask(_listId: string, taskId: string): Promise<void> {
    this.completedIds.push(taskId);
  }

  async reorderTasks(
    _listId: string,
    orderedTasks: readonly { id: string; position: number }[]
  ): Promise<void> {
    this.reordered.push(...orderedTasks);
  }
}

describe('TaskListService', () => {
  it('validates section IDs before provider work and preserves absent-filter compatibility', async () => {
    const repository = new InMemoryTaskListRepository();
    const service = new TaskListService(repository);
    await expect(service.listTasks('list-1', 'active', ' ')).rejects.toBeInstanceOf(
      ValidationError
    );
    await expect(service.listTasks('list-1', 'active', 'tmp-section')).rejects.toBeInstanceOf(
      ValidationError
    );
    expect(await service.listSections('list-1')).toEqual([
      { id: 'waiting', listId: 'list-1', name: 'Waiting' }
    ]);
    expect(await service.listTasks('list-1')).toHaveLength(2);
  });

  it('creates a trimmed named task list', async () => {
    const repository = new InMemoryTaskListRepository();
    const service = new TaskListService(repository);

    await expect(service.createTaskList('  Errands  ')).resolves.toEqual(
      new TaskList('list-2', 'Errands')
    );
  });

  it('validates task-list names', async () => {
    const service = new TaskListService(new InMemoryTaskListRepository());

    await expect(service.createTaskList('   ')).rejects.toBeInstanceOf(ValidationError);
  });

  it('requires explicit deletion and archive confirmations before calling the provider', async () => {
    const repository = new InMemoryTaskListRepository();
    const service = new TaskListService(repository);

    await expect(service.deleteTask('list-1', 'task-1')).rejects.toBeInstanceOf(
      DestructiveActionNotConfirmedError
    );
    await expect(service.deleteTask('list-1', 'task-1', true)).rejects.toBeInstanceOf(
      DestructiveActionNotConfirmedError
    );
    await expect(service.deleteTaskList('list-1', false)).rejects.toBeInstanceOf(
      DestructiveActionNotConfirmedError
    );
    expect(repository.deletedIds).toEqual([]);
    expect(repository.completedIds).toEqual([]);
    expect(repository.archivedIds).toEqual([]);

    await service.deleteTask('list-1', 'task-1', true, true);
    expect(repository.deletedIds).toEqual(['task-1']);
    await expect(service.deleteTaskList('list-1', true)).rejects.toMatchObject({
      code: 'TODOIST_PROJECT_HAS_OPEN_TASKS',
      httpStatus: 409
    });
    const empty = new InMemoryTaskListRepository(undefined, []);
    await expect(new TaskListService(empty).deleteTaskList('list-1', true)).rejects.toMatchObject({
      code: 'TODOIST_PROJECT_ARCHIVE_CONCURRENCY_UNVERIFIABLE',
      httpStatus: 409
    });
    expect(empty.archivedIds).toEqual([]);
    expect(empty.completedIds).toEqual([]);
    expect(empty.deletedIds).toEqual([]);
  });

  it('requires an exact permutation of all active task IDs when reordering', async () => {
    const repository = new InMemoryTaskListRepository();
    const service = new TaskListService(repository);

    await service.reorderTasks('list-1', ['task-2', 'task-1']);
    expect(repository.reordered).toEqual([
      { id: 'task-2', position: 1 },
      { id: 'task-1', position: 2 }
    ]);
    await expect(service.reorderTasks('list-1', ['task-1'])).rejects.toBeInstanceOf(
      ValidationError
    );
    await expect(service.reorderTasks('list-1', ['task-1', 'task-1'])).rejects.toBeInstanceOf(
      ValidationError
    );
  });

  it('validates content before creating and editing tasks', async () => {
    const repository = new InMemoryTaskListRepository();
    const service = new TaskListService(repository);

    await expect(service.createTask('list-1', '  Buy milk ')).resolves.toMatchObject({
      content: 'Buy milk'
    });
    await expect(service.updateTask('list-1', 'task-1', '  Updated ')).resolves.toMatchObject({
      content: 'Updated'
    });
  });
  it('rejects malformed dispatch keys and empty or oversized feedback before repository calls', async () => {
    const service = new TaskListService(new InMemoryTaskListRepository());
    await expect(service.createTask('list-1', 'Task', 'not-uuid')).rejects.toBeInstanceOf(
      ValidationError
    );
    await expect(
      service.createComment('list-1', 'task-1', 'Feedback', 'not-uuid')
    ).rejects.toBeInstanceOf(ValidationError);
    await expect(service.createComment('list-1', 'task-1', ' ')).rejects.toBeInstanceOf(
      ValidationError
    );
    await expect(
      service.createComment('list-1', 'task-1', 'x'.repeat(15001))
    ).rejects.toBeInstanceOf(ValidationError);
  });
});
