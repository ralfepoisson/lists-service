import { randomUUID } from 'node:crypto';
import { Pool } from 'pg';
import { afterAll, describe, expect, it } from 'vitest';

import { PostgresPackingRepository } from '../../src/adapters/postgres/PostgresPackingRepository.js';
import {
  PackingCreationConflictError,
  PackingTemplateUnavailableError
} from '../../src/domain/errors.js';

const databaseUrl = process.env['LISTS_TEST_DATABASE_URL'];

describe.skipIf(!databaseUrl)('PostgresPackingRepository on disposable PostgreSQL', () => {
  const repository = new PostgresPackingRepository(databaseUrl ?? '');
  const fixtures = new Pool({ connectionString: databaseUrl });
  const seedTemplate = async (owner: string): Promise<string> => {
    const id = randomUUID();
    await fixtures.query(
      `INSERT INTO packing_templates (account_id, id, revision, name, categories)
       VALUES ($1, $2, 3, 'Weekend Template', $3::jsonb)`,
      [
        owner,
        id,
        JSON.stringify([
          { id: 'group', name: 'Clothes', items: [{ id: 'one', label: 'Socks', optional: false }] }
        ])
      ]
    );
    return id;
  };

  afterAll(async () => {
    await repository.close();
    await fixtures.end();
  });

  it('creates one durable snapshot across concurrent exact retries and isolates all owner reads', async () => {
    const owner = 'packing-' + randomUUID();
    const templateId = await seedTemplate(owner);
    const input = {
      creationKey: randomUUID(),
      templateId,
      name: 'Weekend trip',
      startsOn: '2026-12-01',
      endsOn: '2026-12-03'
    };

    const [first, second] = await Promise.all([
      repository.createTrip(owner, input),
      repository.createTrip(owner, input)
    ]);
    expect(first.id).toBe(second.id);
    expect(await repository.findTrip(owner, first.id)).toEqual(first);
    expect(await repository.findTrip('other-owner', first.id)).toBeUndefined();
    expect(first).toMatchObject({
      name: 'Weekend trip',
      revision: 1,
      template: { id: templateId, name: 'Weekend Template', revision: 3 },
      categories: [{ id: 'group', items: [{ id: 'one', checked: false }] }],
      startsOn: '2026-12-01',
      endsOn: '2026-12-03',
      deletedAt: null
    });
    expect(
      (
        await fixtures.query(
          'SELECT count(*)::int AS count FROM packing_trips WHERE account_id = $1',
          [owner]
        )
      ).rows[0]
    ).toEqual({ count: 1 });
    await expect(
      repository.createTrip(owner, { ...input, name: 'Different trip' })
    ).rejects.toBeInstanceOf(PackingCreationConflictError);
    await expect(repository.createTrip('other-owner', input)).rejects.toBeInstanceOf(
      PackingTemplateUnavailableError
    );
  });

  it('retains the original snapshot and the replayed identity after template deletion', async () => {
    const owner = 'packing-' + randomUUID();
    const templateId = await seedTemplate(owner);
    const input = { creationKey: randomUUID(), templateId, name: 'Archive-bound trip' };
    const first = await repository.createTrip(owner, input);
    await fixtures.query(
      `UPDATE packing_templates
       SET name = 'Changed', revision = 4, categories = '[]', deleted_at = now()
       WHERE account_id = $1 AND id = $2`,
      [owner, templateId]
    );
    expect(await repository.createTrip(owner, input)).toEqual(first);
    expect(await repository.findTrip(owner, first.id)).toEqual(first);
    await expect(
      repository.createTrip(owner, { ...input, creationKey: randomUUID() })
    ).rejects.toBeInstanceOf(PackingTemplateUnavailableError);
  });
  it('rolls back a rejected create and keeps the key available for a corrected request', async () => {
    const owner = 'packing-' + randomUUID();
    const templateId = await seedTemplate(owner);
    const input = {
      creationKey: randomUUID(),
      templateId,
      name: '  Weekend  ',
      startsOn: '2026-12-03',
      endsOn: '2026-12-01'
    };
    await expect(repository.createTrip(owner, input)).rejects.toMatchObject({ code: '23514' });
    const corrected = { ...input, endsOn: '2026-12-04' };
    const first = await repository.createTrip(owner, corrected);
    expect(await repository.createTrip(owner, { ...corrected, name: 'Weekend' })).toEqual(first);
  });
});
