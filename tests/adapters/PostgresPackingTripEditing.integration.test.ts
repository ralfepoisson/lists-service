import { randomUUID } from 'node:crypto';
import { afterAll, describe, expect, it } from 'vitest';

import { PostgresPackingRepository } from '../../src/adapters/postgres/PostgresPackingRepository.js';

const databaseUrl = process.env['LISTS_TEST_DATABASE_URL'];

describe.skipIf(!databaseUrl)('trip editing in PostgreSQL', () => {
  const repository = new PostgresPackingRepository(databaseUrl ?? '');
  afterAll(() => repository.close());

  it('replays a desired check state, rejects stale conflicts and keeps completed trips in history', async () => {
    const owner = randomUUID();
    const template = await repository.createTemplate(owner, {
      name: 'Template',
      categories: [
        {
          id: 'exit',
          name: 'Leaving',
          items: [{ id: 'locks', label: 'Lock doors', optional: false }]
        }
      ]
    });
    const trip = await repository.createTrip(owner, {
      name: 'Trip',
      templateId: template.id,
      creationKey: randomUUID()
    });
    const requests = await Promise.all([
      repository.setTripItemChecked(owner, trip.id, 1, 'exit', 'locks', true),
      repository.setTripItemChecked(owner, trip.id, 1, 'exit', 'locks', true)
    ]);
    const checked = requests[0];
    expect(requests[1]).toEqual(checked);
    expect(checked.revision).toBe(2);
    expect(checked.categories[0]?.items[0]?.checked).toBe(true);
    await expect(
      repository.setTripItemChecked(owner, trip.id, 1, 'exit', 'locks', false)
    ).rejects.toMatchObject({ code: 'PACKING_REVISION_CONFLICT' });
    expect(await repository.listTrips(owner)).toEqual([checked]);
    expect(await repository.listTrips(randomUUID())).toEqual([]);

    await expect(
      repository.updateTrip(owner, trip.id, 2, {
        name: 'Invalid dates',
        startsOn: '2026-02-30',
        categories: []
      })
    ).rejects.toMatchObject({ code: 'VALIDATION_ERROR' });
    expect(await repository.findTrip(owner, trip.id)).toEqual(checked);

    const edited = await repository.updateTrip(owner, trip.id, 2, {
      name: 'Renamed',
      startsOn: '2026-10-12',
      endsOn: '2026-10-16',
      categories: [{ id: 'local', name: 'For this trip', items: [] }]
    });
    expect(edited.revision).toBe(3);
    expect(edited).toMatchObject({ name: 'Renamed', startsOn: '2026-10-12', endsOn: '2026-10-16' });
    expect(edited.template).toEqual(trip.template);
    expect(await repository.findTemplate(owner, template.id)).toEqual(template);
    await expect(repository.retireTrip(randomUUID(), trip.id, 3)).rejects.toMatchObject({
      code: 'PACKING_TRIP_NOT_FOUND'
    });
    expect(await repository.findTrip(owner, trip.id)).toEqual(edited);

    const retired = await repository.retireTrip(owner, trip.id, 3);
    expect(retired.deletedAt).toBeInstanceOf(Date);
    expect(await repository.retireTrip(owner, trip.id, 3)).toEqual(retired);
    expect(await repository.listTrips(owner)).toEqual([]);
    expect(await repository.findTrip(owner, trip.id)).toBeUndefined();
  });
});
