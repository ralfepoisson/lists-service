import { ValidationError } from './errors.js';
import type { PackingTemplateSnapshot } from './PackingTrip.js';

export type PackingTemplateDraft = Pick<PackingTemplateSnapshot, 'name' | 'categories'>;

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

export function parsePackingTemplate(value: unknown): PackingTemplateDraft {
  const input = record(value);
  const categoryIds = new Set<string>();
  return {
    name: text(input['name'], 'template name', 160).trim(),
    categories: array(input['categories']).map((value) => {
      const category = record(value);
      const itemIds = new Set<string>();
      return {
        id: uniqueId(category['id'], categoryIds),
        name: text(category['name'], 'category name', 160),
        items: array(category['items']).map((value) => {
          const item = record(value);
          const optional = item['optional'];
          if (typeof optional !== 'boolean') {
            throw new ValidationError('Packing list optional state must be a boolean.');
          }
          return {
            id: uniqueId(item['id'], itemIds),
            label: text(item['label'], 'item label', 1000),
            optional
          };
        })
      };
    })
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
