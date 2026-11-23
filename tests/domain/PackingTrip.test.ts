import { describe, expect, it } from 'vitest';
import { PackingTrip, type PackingTemplateSnapshot } from '../../src/domain/PackingTrip.js';

const template: PackingTemplateSnapshot = {
  id: 'template-1',
  name: 'Standard Packing List',
  revision: 3,
  categories: [
    {
      id: 'category-1',
      name: 'General',
      items: [
        { id: 'item-1', label: 'Close windows', optional: false },
        { id: 'item-2', label: 'Bring a book', optional: true }
      ]
    },
    { id: 'category-2', name: 'Empty category', items: [] }
  ]
};

describe('PackingTrip', () => {
  it('snapshots the exact template revision and starts each trip unchecked', () => {
    const source = structuredClone(template);
    const first = PackingTrip.fromTemplate({ id: 'trip-1', name: '  Weekend away  ' }, source);
    const second = PackingTrip.fromTemplate({ id: 'trip-2', name: 'Another weekend' }, source);
    const templateEdit = { ...source, name: 'Updated template', revision: 4, categories: [] };
    const future = PackingTrip.fromTemplate({ id: 'trip-3', name: 'Future' }, templateEdit);

    expect(first.name).toBe('Weekend away');
    expect(first.template).toEqual({
      id: 'template-1',
      name: 'Standard Packing List',
      revision: 3
    });
    expect(first.categories[0]?.items.map((item) => item.checked)).toEqual([false, false]);
    expect(first.categories).not.toBe(second.categories);
    expect(first.categories[0]?.items).not.toBe(second.categories[0]?.items);
    expect(first.categories[0]?.items[0]).not.toBe(source.categories[0]?.items[0]);
    expect(future.categories).toEqual([]);
  });

  it('sets the desired state idempotently and gives category and overall counts', () => {
    const original = PackingTrip.fromTemplate({ id: 'trip-1', name: 'Weekend' }, template);
    const updated = original.withItemChecked('category-1', 'item-1', true);
    expect(updated.withItemChecked('category-1', 'item-1', true)).toBe(updated);
    expect(updated.progress()).toEqual({
      checked: 1,
      total: 2,
      categories: [
        { id: 'category-1', checked: 1, total: 2 },
        { id: 'category-2', checked: 0, total: 0 }
      ]
    });
    expect(updated.withItemChecked('category-1', 'item-1', false).progress().checked).toBe(0);
    expect(original.progress().checked).toBe(0);
  });

  it('rejects empty names and check actions addressed to a missing category or item', () => {
    expect(() => PackingTrip.fromTemplate({ id: 'trip-1', name: ' ' }, template)).toThrow();
    const trip = PackingTrip.fromTemplate({ id: 'trip-1', name: 'Weekend' }, template);
    expect(() => trip.withItemChecked('category-2', 'item-1', true)).toThrow();
    expect(() => trip.withItemChecked('no-category', 'item-1', true)).toThrow();
  });
});
