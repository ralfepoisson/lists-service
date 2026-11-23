import { ValidationError } from './errors.js';
import type { PackingTemplateSnapshot, PackingTrip } from './PackingTrip.js';

export type PackingTemplateDraft = Pick<PackingTemplateSnapshot, 'name' | 'categories'>;

export type PackingTripEdit = {
  readonly name: string;
  readonly categories: PackingTrip['categories'];
  readonly startsOn?: string | null;
  readonly endsOn?: string | null;
};

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new ValidationError('Expected a packing list object.');
  }
  return value as Record<string, unknown>;
}

function array(value: unknown): readonly unknown[] {
  if (!Array.isArray(value)) throw new ValidationError('Expected an ordered packing list array.');
  return value;
}

function text(value: unknown, field: string, maxLength: number): string {
  if (
    typeof value !== 'string' ||
    !value.trim() ||
    value.length > maxLength ||
    value.includes('\0')
  ) {
    throw new ValidationError(`Invalid packing list ${field}.`);
  }
  return value;
}

function uniqueId(value: unknown, seen: Set<string>): string {
  const id = text(value, 'identity', 160);
  if (seen.has(id)) throw new ValidationError('Duplicate packing list identity.');
  seen.add(id);
  return id;
}

function parseCategories<Item>(
  value: unknown,
  itemFields: (item: Record<string, unknown>, id: string, label: string, optional: boolean) => Item
): readonly { readonly id: string; readonly name: string; readonly items: readonly Item[] }[] {
  const categoryIds = new Set<string>();
  return array(value).map((value) => {
    const category = record(value);
    const itemIds = new Set<string>();
    return {
      id: uniqueId(category['id'], categoryIds),
      name: text(category['name'], 'category name', 160),
      items: array(category['items']).map((value) => {
        const item = record(value);
        return itemFields(
          item,
          uniqueId(item['id'], itemIds),
          text(item['label'], 'item label', 1000),
          boolean(item['optional'], 'optional state')
        );
      })
    };
  });
}

function boolean(value: unknown, field: string): boolean {
  if (typeof value !== 'boolean') {
    throw new ValidationError(`Packing list ${field} must be a boolean.`);
  }
  return value;
}

export function parsePackingTemplate(value: unknown): PackingTemplateDraft {
  const input = record(value);
  return {
    name: text(input['name'], 'template name', 160).trim(),
    categories: parseCategories(input['categories'], (_item, id, label, optional) => ({
      id,
      label,
      optional
    }))
  };
}

function tripDate(value: unknown): string | null {
  if (value === undefined || value === null) return null;
  if (
    typeof value === 'string' &&
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    !value.startsWith('0000-')
  ) {
    const date = new Date(value);
    if (!Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value) return value;
  }
  throw new ValidationError('Invalid packing trip date.');
}

export function parsePackingTripEdit(value: unknown): PackingTripEdit {
  const input = record(value);
  const startsOn = tripDate(input['startsOn']);
  const endsOn = tripDate(input['endsOn']);
  if (startsOn && endsOn && startsOn > endsOn) {
    throw new ValidationError('Packing trip end date must follow its start date.');
  }
  return {
    name: text(input['name'], 'trip name', 160).trim(),
    startsOn,
    endsOn,
    categories: parseCategories(input['categories'], (item, id, label, optional) => ({
      id,
      label,
      optional,
      checked: boolean(item['checked'], 'checked state')
    }))
  };
}

export function parseNotionPackingCapture(value: unknown): {
  readonly sourceKey: string;
  readonly template: PackingTemplateDraft;
} {
  const capture = record(value);
  const pageId = text(capture['sourcePageId'], 'Notion page identity', 36);
  const validPageId = /^(?:[\da-f]{32}|[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12})$/i;
  if (!validPageId.test(pageId)) throw new ValidationError('Invalid Notion page identity.');

  return {
    sourceKey: 'notion:' + pageId.replaceAll('-', '').toLowerCase(),
    template: parsePackingTemplate({
      name: capture['templateName'],
      categories: array(capture['categories']).map((value, index) => {
        const category = record(value);
        return {
          id: `notion-category-${index + 1}`,
          name: category['name'],
          items: array(category['items']).map((label, itemIndex) => ({
            id: `notion-item-${itemIndex + 1}`,
            label,
            optional: false
          }))
        };
      })
    })
  };
}
