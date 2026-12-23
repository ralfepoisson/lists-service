import { readFile, readdir } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { Pool, type PoolClient } from 'pg';
import { describe, expect, it } from 'vitest';
import { LoopService } from '../../src/application/LoopService.js';
import { PostgresTagRepository } from '../../src/adapters/postgres/PostgresTagRepository.js';
import { PostgresLoopRepository } from '../../src/adapters/postgres/PostgresLoopRepository.js';
import { Loop, type CalendarReferenceAppend } from '../../src/domain/Loop.js';

type Context = {
  repository: PostgresLoopRepository;
  service: LoopService;
  admin: Pool;
  schema: string;
  application: string;
  dsn: string;
};
const explicitDsn = process.env['CALENDAR_LOOP_TEST_DSN'];
if (explicitDsn) {
  const target = new URL(explicitDsn);
  if (
    target.hostname !== '127.0.0.1' ||
    target.username !== 'lists_test' ||
    target.pathname !== '/postgres' ||
    !target.port ||
    target.port === '5432'
  )
    throw new Error('Calendar release tests require their owned loopback PostgreSQL fixture.');
}
const ownedPool = (): Pool =>
  new Pool(
    explicitDsn ? { connectionString: explicitDsn } : { host: '/tmp', database: 'postgres' }
  );

async function isolated(work: (context: Context) => Promise<void>, legacy = false): Promise<void> {
  const schema = `calendar_loop_test_${randomUUID().replaceAll('-', '')}`;
  const admin = ownedPool();
  let created = false;
  let repository: PostgresLoopRepository | undefined;
  try {
    await admin.query(`CREATE SCHEMA ${schema}`);
    created = true;
    const client = await admin.connect();
    try {
      await client.query(`SET search_path TO ${schema}`);
      for (const name of (await readdir('migrations'))
        .filter((x) => x.endsWith('.sql') && !(legacy && /^00[7-9]_/.test(x)))
        .sort())
        await client.query(await readFile(`migrations/${name}`, 'utf8'));
    } finally {
      client.release();
    }
    const url = new URL(explicitDsn ?? 'postgresql:///postgres');
    if (!explicitDsn) url.searchParams.set('host', '/tmp');
    url.searchParams.set('options', `-c search_path=${schema}`);
    url.searchParams.set('application_name', schema);
    repository = new PostgresLoopRepository(url.toString(), true);
    await work({
      repository,
      service: new LoopService(repository),
      admin,
      schema,
      application: schema,
      dsn: url.toString()
    });
  } finally {
    if (repository) await repository.close();
    if (created) {
      await admin.query(`DROP SCHEMA ${schema} CASCADE`);
      expect(
        (
          await admin.query('SELECT 1 FROM information_schema.schemata WHERE schema_name=$1', [
            schema
          ])
        ).rowCount
      ).toBe(0);
    }
    await admin.end();
  }
}
function append(
  eventId: string = randomUUID(),
  operationId: string = randomUUID()
): CalendarReferenceAppend {
  return {
    eventId,
    operationId,
    record: { kind: 'appointment', recordId: `calendar:${eventId}`, label: 'Calendar event' }
  };
}
async function waitLocks(context: Context, count: number): Promise<void> {
  const until = Date.now() + 4000;
  while (Date.now() < until) {
    const result = await context.admin.query<{ count: number }>(
      "SELECT count(*)::int AS count FROM pg_stat_activity WHERE application_name=$1 AND wait_event_type='Lock'",
      [context.application]
    );
    if (result.rows[0]!.count >= count) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error('The real database writers did not reach the expected lock barrier.');
}
async function hold(context: Context, id: string): Promise<PoolClient> {
  const client = await context.admin.connect();
  await client.query('BEGIN');
  await client.query(`SELECT id FROM ${context.schema}.loops WHERE id=$1 FOR UPDATE`, [id]);
  return client;
}
function observed<T>(work: Promise<T>): Promise<{ value: T } | { error: unknown }> {
  return work.then(
    (value) => ({ value }),
    (error) => ({ error })
  );
}

describe.skipIf(process.env['CALENDAR_LOOP_TEST_PG'] !== 'local-disposable-schema')(
  'Loop mutation real PostgreSQL',
  () => {
    it('retains the exact detached reference and preserves unrelated references', async () =>
      isolated(async (c) => {
        const discarded = {
          kind: 'document' as const,
          recordId: 'original',
          label: 'Original label'
        };
        const kept = { kind: 'task' as const, recordId: 'kept', label: 'Kept label' };
        const loop = await c.service.create('owner', 'creator', {
          title: 'Retention fixture',
          outcome: 'Done',
          relatedRecords: [discarded, kept]
        });
        const updated = await c.service.update('owner', 'editor', loop.id, {
          relatedRecords: [kept],
          expectedVersion: loop.version
        });
        expect(updated.relatedRecords).toEqual([kept]);
        const rows = await c.admin.query<{ record_id: string; label: string }>(
          `SELECT record_id,label FROM ${c.schema}.loop_related_records WHERE loop_id=$1 ORDER BY record_id`,
          [loop.id]
        );
        expect(rows.rows).toEqual([
          { record_id: 'kept', label: 'Kept label' },
          { record_id: 'original', label: 'Original label' }
        ]);
        expect(await c.repository.readReferenceArchive('owner', loop.id)).toEqual({
          version: updated.version,
          records: [{ ...discarded, archivedAt: expect.any(String) }]
        });
        await expect(c.repository.readReferenceArchive('foreign', loop.id)).rejects.toMatchObject({
          httpStatus: 404
        });
        await expect(
          c.service.update('owner', 'editor', loop.id, {
            relatedRecords: [discarded, kept],
            expectedVersion: loop.version
          })
        ).rejects.toMatchObject({ httpStatus: 409 });
        await expect(
          c.admin.query(
            `DELETE FROM ${c.schema}.loop_related_records WHERE loop_id=$1 AND record_id=$2`,
            [loop.id, discarded.recordId]
          )
        ).rejects.toMatchObject({ code: '23514' });
        const restored = await c.service.update('owner', 'restorer', loop.id, {
          relatedRecords: [discarded, kept],
          expectedVersion: updated.version
        });
        expect(restored.relatedRecords).toEqual([discarded, kept]);
        expect((await c.repository.readReferenceArchive('owner', loop.id)).records).toEqual([]);
        const audit = await c.admin.query(
          `SELECT action,label,actor_sub,loop_version FROM ${c.schema}.loop_reference_lifecycle_events WHERE loop_id=$1 ORDER BY loop_version`,
          [loop.id]
        );
        expect(audit.rows).toEqual([
          {
            action: 'archive',
            label: discarded.label,
            actor_sub: 'editor',
            loop_version: updated.version
          },
          {
            action: 'restore',
            label: discarded.label,
            actor_sub: 'restorer',
            loop_version: restored.version
          }
        ]);
      }));

    it('retains the assignment and restores it without changing unrelated tags', async () =>
      isolated(async (c) => {
        const tags = new PostgresTagRepository(c.dsn, true);
        try {
          const loop = await c.service.create('owner', 'creator', {
            title: 'Tag fixture',
            outcome: 'Done'
          });
          const tag = await tags.create('owner', 'Retained');
          const sibling = await tags.create('owner', 'Sibling');
          await tags.assign('owner', tag.id, 'loop', loop.id);
          await tags.assign('owner', sibling.id, 'loop', loop.id);
          const mutation = { actor: 'archiver', expectedVersion: 1 };
          await expect(tags.remove('owner', tag.id, 'loop', loop.id)).rejects.toMatchObject({
            httpStatus: 400
          });
          await expect(
            tags.remove('other', tag.id, 'loop', loop.id, '', mutation)
          ).rejects.toMatchObject({ httpStatus: 409 });
          await tags.remove('owner', tag.id, 'loop', loop.id, '', mutation);
          await tags.remove('owner', tag.id, 'loop', loop.id, '', mutation);
          expect(await tags.forEntity('owner', 'loop', loop.id)).toEqual([
            { ...sibling, version: 1 }
          ]);
          expect(await tags.forEntity('owner', 'loop', loop.id, '', true)).toEqual([
            { ...tag, version: 2, archivedAt: expect.any(Date) }
          ]);
          expect(await tags.explore('owner', tag.id, 'loop', 5, 0)).toEqual([]);
          await expect(tags.assign('owner', tag.id, 'loop', loop.id)).rejects.toMatchObject({
            httpStatus: 409
          });
          await expect(
            tags.assign('owner', tag.id, 'loop', loop.id, '', mutation)
          ).rejects.toMatchObject({ httpStatus: 409 });
          await expect(
            c.admin.query(`DELETE FROM ${c.schema}.lists_tag_assignments WHERE tag_id=$1`, [tag.id])
          ).rejects.toMatchObject({ code: '23514' });
          const restore = { actor: 'restorer', expectedVersion: 2 };
          await tags.assign('owner', tag.id, 'loop', loop.id, '', restore);
          await tags.assign('owner', tag.id, 'loop', loop.id, '', restore);
          await expect(
            tags.remove('owner', tag.id, 'loop', loop.id, '', mutation)
          ).rejects.toMatchObject({ httpStatus: 409 });
          const audit = await c.admin.query(
            `SELECT action,actor_sub,assignment_version FROM ${c.schema}.lists_tag_assignment_events WHERE tag_id=$1 ORDER BY assignment_version`,
            [tag.id]
          );
          expect(audit.rows).toEqual([
            { action: 'archive', actor_sub: 'archiver', assignment_version: 2 },
            { action: 'restore', actor_sub: 'restorer', assignment_version: 3 }
          ]);
          const rows = await c.admin.query(
            `SELECT tag_id FROM ${c.schema}.lists_tag_assignments WHERE account_id=$1 AND entity_id=$2`,
            ['owner', loop.id]
          );
          expect(rows.rows.map((row) => row.tag_id).sort()).toEqual([tag.id, sibling.id].sort());
        } finally {
          await tags.close();
        }
      }));

    it('keeps archive reads and unrelated writes available in the paused rollback runtime', async () =>
      isolated(async (c) => {
        const paused = new PostgresLoopRepository(c.dsn, false);
        const pausedTags = new PostgresTagRepository(c.dsn, false);
        const activeTags = new PostgresTagRepository(c.dsn, true);
        try {
          const original = { kind: 'task' as const, recordId: 'original', label: 'Retained' };
          const loop = await c.service.create('owner', 'creator', {
            title: 'Rollback fixture',
            outcome: 'Done',
            relatedRecords: [original]
          });
          const archived = await c.service.update('owner', 'archiver', loop.id, {
            expectedVersion: loop.version,
            relatedRecords: []
          });
          const activeVersion = await paused.patch(
            'owner',
            loop.id,
            'editor',
            { title: 'Preserved' },
            new Date()
          );
          await expect(
            paused.patch(
              'owner',
              loop.id,
              'editor',
              {
                expectedVersion: activeVersion.version,
                relatedRecords: [original]
              },
              new Date()
            )
          ).rejects.toMatchObject({ httpStatus: 503 });
          expect(await paused.readReferenceArchive('owner', loop.id)).toEqual({
            version: archived.version + 1,
            records: [{ ...original, archivedAt: expect.any(String) }]
          });
          expect((await paused.findById('owner', loop.id))?.relatedRecords).toEqual([]);
          const tag = await activeTags.create('owner', 'Retained tag');
          await activeTags.assign('owner', tag.id, 'loop', loop.id);
          await activeTags.remove('owner', tag.id, 'loop', loop.id, '', {
            actor: 'editor',
            expectedVersion: 1
          });
          await expect(
            pausedTags.assign('owner', tag.id, 'loop', loop.id, '', {
              actor: 'editor',
              expectedVersion: 2
            })
          ).rejects.toMatchObject({ httpStatus: 503 });
          expect(await pausedTags.forEntity('owner', 'loop', loop.id)).toEqual([]);
          expect(await pausedTags.forEntity('owner', 'loop', loop.id, '', true)).toEqual([
            { ...tag, version: 2, archivedAt: expect.any(Date) }
          ]);
          const independentTag = await pausedTags.create('owner', 'Independent');
          expect(await pausedTags.assign('owner', independentTag.id, 'loop', loop.id)).toEqual([
            { ...independentTag, version: 1 }
          ]);
        } finally {
          await Promise.all([paused.close(), pausedTags.close(), activeTags.close()]);
        }
      }));

    it('persists integer freshness, rejects foreign owners and makes identical scalar updates no-ops', async () =>
      isolated(async (c) => {
        const loop = await c.service.create('owner', 'author', {
          title: 'Fixture',
          outcome: 'Done'
        });
        expect((await c.repository.findById('owner', loop.id))?.version).toBe(1);
        await expect(
          c.service.update('foreign', 'other', loop.id, { title: 'Hidden' })
        ).rejects.toMatchObject({ httpStatus: 404 });
        await expect(
          c.service.appendReference('foreign', 'other', loop.id, append())
        ).rejects.toMatchObject({ httpStatus: 404 });
        expect(
          (await c.service.update('owner', 'other', loop.id, { title: 'Fixture' })).version
        ).toBe(1);
        expect(
          (
            await c.admin.query(
              `SELECT count(*)::int AS count FROM ${c.schema}.loop_append_operations`
            )
          ).rows[0].count
        ).toBe(0);
      }));

    it('serializes append followed by metadata patch and rejects a legacy stale snapshot save', async () =>
      isolated(async (c) => {
        const loop = await c.service.create('owner', 'author', {
            title: 'Before',
            outcome: 'Done'
          }),
          input = append();
        const barrier = await hold(c, loop.id);
        try {
          const first = observed(c.service.appendReference('owner', 'agent', loop.id, input));
          await waitLocks(c, 1);
          const second = observed(c.service.update('owner', 'human', loop.id, { title: 'After' }));
          await waitLocks(c, 2);
          await barrier.query('COMMIT');
          expect(await first).toHaveProperty('value');
          expect(await second).toHaveProperty('value');
        } finally {
          await barrier.query('ROLLBACK');
          barrier.release();
        }
        const current = await c.service.get('owner', loop.id);
        expect(current.title).toBe('After');
        expect(current.relatedRecords).toEqual([input.record]);
        expect(current.version).toBe(3);
        await expect(
          c.repository.save(new Loop({ ...loop, title: 'Stale' }))
        ).rejects.toMatchObject({ httpStatus: 409 });
        expect((await c.service.get('owner', loop.id)).version).toBe(3);
      }));

    it.each(['append-first', 'close-first'])(
      'locks closure and append in both actual wait orders: %s',
      async (order) =>
        isolated(async (c) => {
          const loop = await c.service.create('owner', 'author', {
              title: 'Fixture',
              outcome: 'Done'
            }),
            input = append();
          const barrier = await hold(c, loop.id);
          try {
            const first = observed<unknown>(
              order === 'append-first'
                ? c.service.appendReference('owner', 'agent', loop.id, input)
                : c.service.close('owner', 'human', loop.id, true)
            );
            await waitLocks(c, 1);
            const second = observed<unknown>(
              order === 'append-first'
                ? c.service.close('owner', 'human', loop.id, true)
                : c.service.appendReference('owner', 'agent', loop.id, input)
            );
            await waitLocks(c, 2);
            await barrier.query('COMMIT');
            const one = await first,
              two = await second;
            expect(one).toHaveProperty('value');
            if (order === 'close-first') expect(two).toMatchObject({ error: { httpStatus: 409 } });
            else expect(two).toHaveProperty('value');
          } finally {
            await barrier.query('ROLLBACK');
            barrier.release();
          }
          const current = await c.service.get('owner', loop.id);
          expect(current.status).toBe('closed');
          expect(current.relatedRecords).toEqual(order === 'append-first' ? [input.record] : []);
          expect(current.version).toBe(order === 'append-first' ? 3 : 2);
          expect((await c.service.close('owner', 'human', loop.id, true)).version).toBe(
            current.version
          );
        })
    );

    it('serializes distinct appends and disjoint metadata patches without dropping any field', async () =>
      isolated(async (c) => {
        const loop = await c.service.create('owner', 'author', {
            title: 'Before',
            outcome: 'Done'
          }),
          one = append(),
          two = append();
        const barrier = await hold(c, loop.id);
        try {
          const a = observed(c.service.appendReference('owner', 'agent', loop.id, one));
          await waitLocks(c, 1);
          const b = observed(c.service.appendReference('owner', 'agent', loop.id, two));
          await waitLocks(c, 2);
          const d = observed(c.service.update('owner', 'human', loop.id, { title: 'Title' }));
          await waitLocks(c, 3);
          const e = observed(c.service.update('owner', 'human', loop.id, { outcome: 'Outcome' }));
          await waitLocks(c, 4);
          await barrier.query('COMMIT');
          for (const value of await Promise.all([a, b, d, e]))
            expect(value).toHaveProperty('value');
        } finally {
          await barrier.query('ROLLBACK');
          barrier.release();
        }
        const current = await c.service.get('owner', loop.id);
        expect(current.relatedRecords).toEqual([one.record, two.record]);
        expect(current).toMatchObject({ title: 'Title', outcome: 'Outcome', version: 5 });
      }));

    it('receipts prevent retry after explicit human unlink and retain immutable binding after closure', async () =>
      isolated(async (c) => {
        const loop = await c.service.create('owner', 'author', {
            title: 'Fixture',
            outcome: 'Done'
          }),
          input = append();
        const first = await c.service.appendReference('owner', 'agent', loop.id, input);
        expect(first).toMatchObject({
          appended: true,
          replayed: false,
          referencePresent: true,
          appliedVersion: 2
        });
        const duplicate = await c.service.appendReference(
          'owner',
          'agent',
          loop.id,
          append(input.eventId)
        );
        expect(duplicate).toMatchObject({ appended: false, replayed: false, appliedVersion: 2 });
        expect(duplicate.loop.version).toBe(2);
        await expect(
          c.service.update('owner', 'human', loop.id, { relatedRecords: [] })
        ).rejects.toMatchObject({ httpStatus: 400 });
        await expect(
          c.service.update('owner', 'human', loop.id, { relatedRecords: [], expectedVersion: 1 })
        ).rejects.toMatchObject({ httpStatus: 409 });
        const unlinked = await c.service.update('owner', 'human', loop.id, {
          relatedRecords: [],
          expectedVersion: 2
        });
        expect(unlinked.version).toBe(3);
        const replay = await c.service.appendReference('owner', 'agent', loop.id, input);
        expect(replay).toMatchObject({
          appended: false,
          replayed: true,
          referencePresent: false,
          appliedVersion: 2
        });
        expect(replay.loop.version).toBe(3);
        await c.service.close('owner', 'human', loop.id, true);
        const closed = await c.service.appendReference('owner', 'agent', loop.id, input);
        expect(closed.referencePresent).toBe(false);
        expect(closed.appliedVersion).toBe(2);
        expect(closed.loop.version).toBe(4);
        await expect(
          c.service.appendReference(
            'owner',
            'agent',
            loop.id,
            append(randomUUID(), input.operationId)
          )
        ).rejects.toMatchObject({ httpStatus: 409 });
        const other = await c.service.create('owner', 'author', {
          title: 'Another',
          outcome: 'Done'
        });
        await expect(
          c.service.appendReference('owner', 'agent', other.id, input)
        ).rejects.toMatchObject({ httpStatus: 409 });
        const before = await c.admin.query(
          `SELECT * FROM ${c.schema}.loop_append_operations ORDER BY operation_id`
        );
        const client = await c.admin.connect();
        try {
          await client.query(`SET search_path TO ${c.schema}`);
          await client.query(await readFile('migrations/007_loop_mutation_versions.sql', 'utf8'));
        } finally {
          client.release();
        }
        expect(
          (
            await c.admin.query(
              `SELECT * FROM ${c.schema}.loop_append_operations ORDER BY operation_id`
            )
          ).rows
        ).toEqual(before.rows);
      }));

    it('a repeated seed leaves an explicitly detached link archived while adding a different link', async () =>
      isolated(async (c) => {
        const original = { kind: 'task' as const, recordId: 'original', label: 'Original' };
        const sibling = { kind: 'document' as const, recordId: 'new', label: 'New addition' };
        const seed = {
          seedKey: 'seed',
          title: 'Seed fixture',
          description: 'Preserved',
          outcome: 'Done'
        };
        const created = await c.service.createSeeded('owner', 'agent', {
          ...seed,
          relatedRecords: [original]
        });
        await c.service.update('owner', 'human', created.loop.id, {
          expectedVersion: created.loop.version,
          relatedRecords: []
        });
        const replay = await c.service.createSeeded('owner', 'agent', {
          ...seed,
          relatedRecords: [original, sibling]
        });
        expect(replay.loop.relatedRecords).toEqual([sibling]);
        expect((await c.repository.readReferenceArchive('owner', created.loop.id)).records).toEqual(
          [{ ...original, archivedAt: expect.any(String) }]
        );
      }));

    it('bumps versions for actual seeded-reference and comment mutations while preserving seed scalars', async () =>
      isolated(async (c) => {
        const original = await c.service.createSeeded('owner', 'author', {
          seedKey: 'seed',
          title: 'Keep title',
          description: 'Keep details',
          outcome: 'Done'
        });
        expect(original.loop.version).toBe(1);
        const input = {
          seedKey: 'seed',
          title: 'Do not replace',
          description: 'Do not replace',
          outcome: 'Different',
          relatedRecords: [{ kind: 'task' as const, recordId: 'task', label: 'Task' }]
        };
        const added = await c.service.createSeeded('owner', 'agent', input);
        expect(added.loop).toMatchObject({
          version: 2,
          title: 'Keep title',
          description: 'Keep details'
        });
        expect((await c.service.createSeeded('owner', 'agent', input)).loop.version).toBe(2);
        await c.service.addComment('owner', 'author', original.loop.id, 'A bounded comment');
        expect((await c.service.get('owner', original.loop.id)).version).toBe(3);
        await c.service.close('owner', 'author', original.loop.id, true);
        await expect(
          c.service.createSeeded('owner', 'agent', {
            ...input,
            relatedRecords: [{ kind: 'task', recordId: 'new', label: 'New' }]
          })
        ).rejects.toMatchObject({ httpStatus: 409 });
      }));
    it('serializes identical operation retries and rejects replacement made stale while waiting', async () =>
      isolated(async (c) => {
        const loop = await c.service.create('owner', 'author', {
            title: 'Fixture',
            outcome: 'Done'
          }),
          input = append();
        const barrier = await hold(c, loop.id);
        try {
          const one = observed(c.service.appendReference('owner', 'agent', loop.id, input));
          await waitLocks(c, 1);
          const two = observed(c.service.appendReference('owner', 'agent', loop.id, input));
          await waitLocks(c, 2);
          const replace = observed(
            c.service.update('owner', 'human', loop.id, { relatedRecords: [], expectedVersion: 1 })
          );
          await waitLocks(c, 3);
          await barrier.query('COMMIT');
          expect(await one).toMatchObject({ value: { appended: true, appliedVersion: 2 } });
          expect(await two).toMatchObject({
            value: { appended: false, replayed: true, appliedVersion: 2 }
          });
          expect(await replace).toMatchObject({ error: { httpStatus: 409 } });
        } finally {
          await barrier.query('ROLLBACK');
          barrier.release();
        }
        const current = await c.service.get('owner', loop.id);
        expect(current.relatedRecords).toEqual([input.record]);
        expect(current.version).toBe(2);
        expect(
          (
            await c.admin.query(
              `SELECT count(*)::int AS count FROM ${c.schema}.loop_append_operations`
            )
          ).rows[0].count
        ).toBe(1);
      }));

    it('backfills version1 without changing prior rows or references and migration replay is harmless', async () =>
      isolated(async (c) => {
        const id = randomUUID();
        await c.admin.query(
          `INSERT INTO ${c.schema}.loops(id,account_id,title,outcome,status,created_by_sub,updated_by_sub,created_at,updated_at) VALUES($1,'owner','Preserved','Done','open','author','author',now(),now())`,
          [id]
        );
        await c.admin.query(
          `INSERT INTO ${c.schema}.loop_related_records(loop_id,record_kind,record_id,label,ordinal) VALUES($1,'task','task','Task',0)`,
          [id]
        );
        const before = (
          await c.admin.query(`SELECT row_to_json(l) AS row FROM ${c.schema}.loops l WHERE id=$1`, [
            id
          ])
        ).rows[0].row as Record<string, unknown>;
        expect(before['version']).toBeUndefined();
        const client = await c.admin.connect();
        try {
          await client.query(`SET search_path TO ${c.schema}`);
          const sql = await readFile('migrations/007_loop_mutation_versions.sql', 'utf8');
          await client.query(sql);
          await client.query(sql);
          await client.query(await readFile('migrations/008_loop_reference_retention.sql', 'utf8'));
        } finally {
          client.release();
        }
        const after = (
          await c.admin.query(`SELECT row_to_json(l) AS row FROM ${c.schema}.loops l WHERE id=$1`, [
            id
          ])
        ).rows[0].row as Record<string, unknown>;
        expect(after['version']).toBe(1);
        delete after['version'];
        expect(after).toEqual(before);
        const loop = await c.service.get('owner', id);
        expect(loop.version).toBe(1);
        expect(loop.relatedRecords).toEqual([{ kind: 'task', recordId: 'task', label: 'Task' }]);
      }, true));
    it('checks first-append freshness after a blocked metadata change, but replays old intent after human unlink', async () =>
      isolated(async (c) => {
        const loop = await c.service.create('owner', 'author', {
          title: 'Before',
          outcome: 'Done'
        });
        const input = { ...append(), expectedVersion: 1 };
        const barrier = await hold(c, loop.id);
        try {
          const human = observed(
            c.service.update('owner', 'human', loop.id, { title: 'New meaning' })
          );
          await waitLocks(c, 1);
          const agent = observed(c.service.appendReference('owner', 'agent', loop.id, input));
          await waitLocks(c, 2);
          await barrier.query('COMMIT');
          expect(await human).toHaveProperty('value');
          expect(await agent).toMatchObject({ error: { httpStatus: 409 } });
        } finally {
          await barrier.query('ROLLBACK');
          barrier.release();
        }
        expect((await c.service.get('owner', loop.id)).relatedRecords).toEqual([]);
        expect(
          (
            await c.admin.query(
              `SELECT count(*)::int AS count FROM ${c.schema}.loop_append_operations`
            )
          ).rows[0].count
        ).toBe(0);
        const current = await c.service.get('owner', loop.id),
          fresh = { ...input, expectedVersion: current.version };
        const applied = await c.service.appendReference('owner', 'agent', loop.id, fresh);
        expect(applied.appliedVersion).toBe(3);
        await c.service.update('owner', 'human', loop.id, {
          relatedRecords: [],
          expectedVersion: 3
        });
        await expect(
          c.service.appendReference('owner', 'agent', loop.id, {
            ...fresh,
            operationId: randomUUID(),
            expectedVersion: 4
          })
        ).rejects.toMatchObject({ httpStatus: 409 });
        await c.service.close('owner', 'human', loop.id, true);
        const replay = await c.service.appendReference('owner', 'agent', loop.id, fresh);
        expect(replay).toMatchObject({
          appended: false,
          replayed: true,
          referencePresent: false,
          appliedVersion: 3
        });
        expect(replay.loop.version).toBe(5);
        const changedFence = await c.service.appendReference('owner', 'agent', loop.id, {
          ...fresh,
          expectedVersion: 999
        });
        expect(changedFence).toMatchObject({
          appended: false,
          replayed: true,
          referencePresent: false,
          appliedVersion: 3
        });
        expect(changedFence.loop.version).toBe(5);
      }));
    it('bounds literal owner-only Calendar Loop search in PostgreSQL before transport', async () =>
      isolated(async (c) => {
        for (const title of [
          'Calendar candidate 1',
          'Calendar candidate 2',
          'Calendar candidate 3',
          'Literal % source'
        ])
          await c.service.create('owner', 'author', { title, outcome: 'Fixture outcome' });
        await c.service.create('foreign', 'other', {
          title: 'Calendar candidate foreign',
          outcome: 'Foreign fixture'
        });
        const rows = await c.repository.list('owner', 'open', {
          query: 'Calendar candidate',
          limit: 2
        });
        expect(rows).toHaveLength(2);
        expect(rows.every((row) => row.accountId === 'owner')).toBe(true);
        expect(
          (await c.repository.list('owner', 'open', { query: '% source', limit: 5 })).map(
            (row) => row.title
          )
        ).toEqual(['Literal % source']);
        await expect(
          c.repository.list('owner', 'open', { query: 'Calendar', limit: 6 })
        ).rejects.toThrow();
      }));
  }
);
