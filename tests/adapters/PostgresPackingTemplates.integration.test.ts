import { randomUUID } from 'node:crypto';
import { afterAll, describe, expect, it } from 'vitest';

import { PostgresPackingRepository } from '../../src/adapters/postgres/PostgresPackingRepository.js';

const databaseUrl = process.env['LISTS_TEST_DATABASE_URL'];
const standard = {
  name: 'Standard Packing List',
  categories: [
    {
      id: 'exit',
      name: 'On my way out',
      items: [{ id: 'windows', label: 'Close windows', optional: false }]
    },
    { id: 'general', name: 'General', items: [] }
  ]
};

describe.skipIf(!databaseUrl)('packing templates on disposable PostgreSQL', () => {
  const repository = new PostgresPackingRepository(databaseUrl ?? '');

  afterAll(async () => {
    await repository.close();
  });

  it('creates, duplicates, edits, orders and retires templates without changing an existing trip', async () => {
    const owner = 'packing-' + randomUUID();
    const master = await repository.createTemplate(owner, standard);
    const winter = await repository.duplicateTemplate(owner, master.id, master.revision, 'Winter');
    const trip = await repository.createTrip(owner, {
      templateId: master.id,
      name: 'Old trip',
      creationKey: randomUUID()
    });
    expect((await repository.listTemplates(owner)).map((template) => template.name)).toEqual([
      'Standard Packing List',
      'Winter'
    ]);

    const updated = await repository.updateTemplate(owner, master.id, 1, {
      name: 'Reordered master',
      categories: [...standard.categories].reverse()
    });
    expect(updated.revision).toBe(2);
    expect(updated.categories.map((category) => category.id)).toEqual(['general', 'exit']);
    expect((await repository.findTemplate(owner, winter.id))?.categories).toEqual(
      standard.categories
    );
    await expect(repository.updateTemplate(owner, master.id, 1, standard)).rejects.toMatchObject({
      code: 'PACKING_REVISION_CONFLICT'
    });

    await repository.retireTemplate(owner, master.id, 2);
    expect(await repository.findTemplate(owner, master.id)).toBeUndefined();
    expect((await repository.listTemplates(owner)).map((template) => template.id)).toEqual([
      winter.id
    ]);
    expect(await repository.findTrip(owner, trip.id)).toEqual(trip);
    const stranger = 'packing-' + randomUUID();
    expect(await repository.listTemplates(stranger)).toEqual([]);
    await expect(repository.updateTemplate(stranger, winter.id, 1, standard)).rejects.toMatchObject(
      {
        code: 'PACKING_TEMPLATE_NOT_FOUND'
      }
    );
  });

  it('imports one default per owner even across concurrent retries, edits and retirement', async () => {
    const owner = 'packing-' + randomUUID();
    const source = 'notion/standard-packing-list';
    const [a, b] = await Promise.all([
      repository.importTemplate(owner, source, standard),
      repository.importTemplate(owner, source, standard)
    ]);
    expect(a.template.id).toBe(b.template.id);
    expect([a.created, b.created].sort()).toEqual([false, true]);
    const edited = await repository.updateTemplate(owner, a.template.id, 1, {
      ...standard,
      name: 'My default'
    });
    expect(await repository.importTemplate(owner, source, standard)).toEqual({
      template: edited,
      created: false,
      retired: false
    });
    await repository.retireTemplate(owner, edited.id, 2);
    expect(await repository.importTemplate(owner, source, standard)).toMatchObject({
      template: { id: edited.id, name: 'My default' },
      created: false,
      retired: true
    });
    expect(await repository.listTemplates(owner)).toEqual([]);
    const other = await repository.importTemplate('packing-' + randomUUID(), source, standard);
    expect(other.created).toBe(true);
    expect(other.template.id).not.toBe(a.template.id);
  });
});
