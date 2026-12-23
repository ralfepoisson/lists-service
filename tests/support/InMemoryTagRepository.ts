import { TagAssignmentConflictError, ValidationError } from '../../src/domain/errors.js';
import type {
  Tag,
  TagAssignment,
  TagAssignmentMutation,
  TagEntityKind,
  TagRepository,
  TaggedEntity
} from '../../src/application/ports/TagRepository.js';

export class InMemoryTagRepository implements TagRepository {
  private readonly tags = new Map<string, Tag[]>();
  private readonly assignments = new Map<
    string,
    {
      tagId: string;
      kind: TagEntityKind;
      entityId: string;
      listId: string;
      version: number;
      archivedAt?: Date;
    }[]
  >();
  async list(accountId: string, query: string, limit: number, offset: number): Promise<Tag[]> {
    return (this.tags.get(accountId) ?? [])
      .filter((tag) =>
        tag.name.toLocaleLowerCase('en-GB').includes(query.toLocaleLowerCase('en-GB'))
      )
      .slice(offset, offset + limit);
  }
  async create(accountId: string, name: string): Promise<Tag> {
    const tags = this.tags.get(accountId) ?? [];
    const existing = tags.find(
      (tag) => tag.name.toLocaleLowerCase('en-GB') === name.toLocaleLowerCase('en-GB')
    );
    if (existing) return existing;
    const tag = { id: `tag-${tags.length + 1}`, name };
    tags.push(tag);
    this.tags.set(accountId, tags);
    return tag;
  }
  async forEntity(
    accountId: string,
    kind: TagEntityKind,
    entityId: string,
    listId = '',
    archived = false
  ): Promise<TagAssignment[]> {
    const matches = (this.assignments.get(accountId) ?? []).filter(
      (item) =>
        item.kind === kind &&
        item.entityId === entityId &&
        item.listId === listId &&
        Boolean(item.archivedAt) === archived
    );
    return (this.tags.get(accountId) ?? []).flatMap((tag) => {
      const assignment = matches.find((item) => item.tagId === tag.id);
      if (!assignment) return [];
      return [
        {
          ...tag,
          version: assignment.version,
          ...(assignment.archivedAt ? { archivedAt: assignment.archivedAt } : {})
        }
      ];
    });
  }
  async assign(
    accountId: string,
    tagId: string,
    kind: TagEntityKind,
    entityId: string,
    listId = '',
    mutation?: TagAssignmentMutation
  ): Promise<TagAssignment[]> {
    const assignments = this.assignments.get(accountId) ?? [];
    if (!(this.tags.get(accountId) ?? []).some((tag) => tag.id === tagId))
      throw new ValidationError('The tag does not belong to the authenticated tenant.');
    const current = assignments.find(
      (item) =>
        item.tagId === tagId &&
        item.kind === kind &&
        item.entityId === entityId &&
        item.listId === listId
    );
    if (mutation?.expectedVersion !== undefined) {
      if (!current) throw new TagAssignmentConflictError();
      if (current.archivedAt && current.version === mutation.expectedVersion) {
        delete current.archivedAt;
        current.version++;
      } else if (current.archivedAt || current.version !== mutation.expectedVersion + 1)
        throw new TagAssignmentConflictError();
    } else if (current?.archivedAt) throw new TagAssignmentConflictError();
    else if (!current) assignments.push({ tagId, kind, entityId, listId, version: 1 });
    this.assignments.set(accountId, assignments);
    return this.forEntity(accountId, kind, entityId, listId);
  }
  async remove(
    accountId: string,
    tagId: string,
    kind: TagEntityKind,
    entityId: string,
    listId = '',
    mutation?: TagAssignmentMutation
  ): Promise<TagAssignment[]> {
    const expected = mutation?.expectedVersion;
    if (expected === undefined)
      throw new ValidationError('expectedVersion must be a positive integer.');
    const current = (this.assignments.get(accountId) ?? []).find(
      (item) =>
        item.tagId === tagId &&
        item.kind === kind &&
        item.entityId === entityId &&
        item.listId === listId
    );
    if (!current) throw new TagAssignmentConflictError();
    if (!current.archivedAt && current.version === expected) {
      current.archivedAt = new Date();
      current.version++;
    } else if (!current.archivedAt || current.version !== expected + 1)
      throw new TagAssignmentConflictError();
    return this.forEntity(accountId, kind, entityId, listId);
  }
  async explore(
    accountId: string,
    tagId: string,
    kind: TagEntityKind,
    limit: number,
    offset: number
  ): Promise<TaggedEntity[]> {
    return (this.assignments.get(accountId) ?? [])
      .filter((item) => item.tagId === tagId && item.kind === kind && !item.archivedAt)
      .slice(offset, offset + limit)
      .map((item) => ({
        kind,
        id: item.entityId,
        ...(kind === 'task' ? { listId: item.listId } : {}),
        label: item.entityId
      }));
  }
}
