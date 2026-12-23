import { randomUUID } from 'node:crypto';
import { Pool, type PoolClient } from 'pg';
import type {
  Tag,
  TagAssignment,
  TagAssignmentMutation,
  TagEntityKind,
  TagRepository,
  TaggedEntity
} from '../../application/ports/TagRepository.js';
import {
  RelationshipWritesPausedError,
  TagAssignmentConflictError,
  ValidationError
} from '../../domain/errors.js';

interface TagRow {
  readonly id: string;
  readonly name: string;
}
interface AssignmentRow extends TagRow {
  readonly version: number;
  readonly archived_at: Date | null;
}
interface EntityRow {
  readonly entity_id: string;
  readonly list_id: string;
}

export class PostgresTagRepository implements TagRepository {
  private readonly pool: Pool;
  constructor(
    databaseUrl: string,
    private readonly relationshipArchiveWrites = false
  ) {
    this.pool = new Pool({ connectionString: databaseUrl });
  }
  async close(): Promise<void> {
    await this.pool.end();
  }

  async list(accountId: string, query: string, limit: number, offset: number): Promise<Tag[]> {
    const result = await this.pool.query<TagRow>(
      `SELECT id, name FROM lists_tags WHERE account_id = $1 AND strpos(normalized_name, lower($2)) > 0 ORDER BY normalized_name, id LIMIT $3 OFFSET $4`,
      [accountId, query, limit, offset]
    );
    return result.rows;
  }

  async create(accountId: string, name: string): Promise<Tag> {
    const normalized = name.toLocaleLowerCase('en-GB');
    const result = await this.pool.query<TagRow>(
      `INSERT INTO lists_tags (id, account_id, name, normalized_name) VALUES ($1, $2, $3, $4)
       ON CONFLICT (account_id, normalized_name) DO UPDATE SET normalized_name = EXCLUDED.normalized_name
       RETURNING id, name`,
      [randomUUID(), accountId, name, normalized]
    );
    return result.rows[0] as TagRow;
  }

  async forEntity(
    accountId: string,
    kind: TagEntityKind,
    entityId: string,
    listId = '',
    archived = false
  ): Promise<TagAssignment[]> {
    return this.readAssignments(this.pool, accountId, kind, entityId, listId, archived);
  }

  private async readAssignments(
    connection: Pool | PoolClient,
    accountId: string,
    kind: TagEntityKind,
    entityId: string,
    listId: string,
    archived: boolean
  ): Promise<TagAssignment[]> {
    const result = await connection.query<AssignmentRow>(
      `SELECT t.id,t.name,a.version,a.archived_at FROM lists_tag_assignments a
       JOIN lists_tags t ON t.account_id=a.account_id AND t.id=a.tag_id
       WHERE a.account_id=$1 AND a.entity_kind=$2 AND a.entity_id=$3 AND a.list_id=$4
         AND (a.archived_at IS NOT NULL)=$5 ORDER BY t.normalized_name`,
      [accountId, kind, entityId, listId, archived]
    );
    return result.rows.map(({ id, name, version, archived_at }) => ({
      id,
      name,
      version,
      ...(archived_at === null ? {} : { archivedAt: archived_at })
    }));
  }

  async assign(
    accountId: string,
    tagId: string,
    kind: TagEntityKind,
    entityId: string,
    listId = '',
    mutation?: TagAssignmentMutation
  ): Promise<TagAssignment[]> {
    return this.change(false, accountId, tagId, kind, entityId, listId, mutation);
  }

  async remove(
    accountId: string,
    tagId: string,
    kind: TagEntityKind,
    entityId: string,
    listId = '',
    mutation?: TagAssignmentMutation
  ): Promise<TagAssignment[]> {
    if (
      !mutation ||
      !Number.isSafeInteger(mutation.expectedVersion) ||
      mutation.expectedVersion! < 1
    )
      throw new ValidationError('expectedVersion must be a positive integer.');
    return this.change(true, accountId, tagId, kind, entityId, listId, mutation);
  }

  private async change(
    archive: boolean,
    accountId: string,
    tagId: string,
    kind: TagEntityKind,
    entityId: string,
    listId: string,
    mutation?: TagAssignmentMutation
  ): Promise<TagAssignment[]> {
    const expected = mutation?.expectedVersion;
    if (
      expected !== undefined &&
      (!Number.isSafeInteger(expected) || expected < 1 || !mutation?.actor)
    )
      throw new ValidationError(
        'A positive expectedVersion and authenticated subject are required.'
      );
    const args = [accountId, tagId, kind, listId, entityId];
    const identity =
      'account_id=$1 AND tag_id=$2 AND entity_kind=$3 AND list_id=$4 AND entity_id=$5';
    const client = await this.pool.connect();
    try {
      await client.query('BEGIN');
      if (expected === undefined) {
        const owned = await client.query(
          'SELECT 1 FROM lists_tags WHERE account_id=$1 AND id=$2',
          args.slice(0, 2)
        );
        if (owned.rowCount !== 1)
          throw new ValidationError('The tag does not belong to the authenticated tenant.');
        await client.query(
          `INSERT INTO lists_tag_assignments(account_id,tag_id,entity_kind,list_id,entity_id,provider)
           VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING`,
          [...args, kind === 'loop' ? 'lists' : 'todoist']
        );
      }
      const current = (
        await client.query<Pick<AssignmentRow, 'version' | 'archived_at'>>(
          `SELECT version,archived_at FROM lists_tag_assignments WHERE ${identity} FOR UPDATE`,
          args
        )
      ).rows[0];
      if (!current) throw new TagAssignmentConflictError();
      const archived = current.archived_at !== null;
      if (expected === undefined && archived)
        throw new TagAssignmentConflictError(
          'Restore requires the archived tag assignment version.'
        );
      if (expected !== undefined) {
        if (archived !== archive && current.version === expected) {
          if (!this.relationshipArchiveWrites) throw new RelationshipWritesPausedError();
          await client.query(
            `WITH changed AS (
              UPDATE lists_tag_assignments SET version=version+1,
                archived_at=CASE WHEN $6::boolean THEN CURRENT_TIMESTAMP ELSE NULL END
              WHERE ${identity} RETURNING version
             ) INSERT INTO lists_tag_assignment_events
               (account_id,tag_id,entity_kind,list_id,entity_id,assignment_version,action,actor_sub,occurred_at)
             SELECT $1,$2,$3,$4,$5,version,CASE WHEN $6::boolean THEN 'archive' ELSE 'restore' END,$7,CURRENT_TIMESTAMP
               FROM changed`,
            [...args, archive, mutation!.actor]
          );
        } else if (archived !== archive || current.version !== expected + 1) {
          throw new TagAssignmentConflictError();
        }
      }
      const tags = await this.readAssignments(client, accountId, kind, entityId, listId, false);
      await client.query('COMMIT');
      return tags;
    } catch (error) {
      await client.query('ROLLBACK');
      throw error;
    } finally {
      client.release();
    }
  }

  async explore(
    accountId: string,
    tagId: string,
    kind: TagEntityKind,
    limit: number,
    offset: number,
    status: 'open' | 'closed' | 'all' = 'open'
  ): Promise<TaggedEntity[]> {
    const result = await this.pool.query<EntityRow>(
      `SELECT a.entity_id, a.list_id FROM lists_tag_assignments a
       WHERE a.account_id = $1 AND a.tag_id = $2 AND a.entity_kind = $3
         AND a.archived_at IS NULL
         AND (a.entity_kind <> 'loop' OR $6 = 'all' OR EXISTS (
           SELECT 1 FROM loops l WHERE l.account_id = a.account_id AND l.id::text = a.entity_id AND l.status = $6
         ))
       ORDER BY a.created_at DESC, a.entity_id LIMIT $4 OFFSET $5`,
      [accountId, tagId, kind, limit, offset, status]
    );
    return result.rows.map((row) => ({
      kind,
      id: row.entity_id,
      ...(kind === 'task' ? { listId: row.list_id } : {}),
      label: row.entity_id
    }));
  }
}
