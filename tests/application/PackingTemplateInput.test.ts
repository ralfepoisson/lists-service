import { describe, expect, it } from 'vitest';

import {
  parseNotionPackingCapture,
  parsePackingTemplate
} from '../../src/domain/PackingTemplateInput.js';

const pageId = '123456781234123412341234567890ab';
const capture = {
  sourcePageId: pageId,
  templateName: 'Standard Packing List',
  categories: [
    { name: 'Before leaving', items: ['  Keep wording exactly  ', 'Doors'] },
    { name: 'General', items: [] }
  ]
};

describe('packing template input', () => {
  it('keeps the original Notion wording and order under a stable page identity', () => {
    const result = parseNotionPackingCapture(capture);
    expect(result.sourceKey).toBe('notion:' + pageId);
    expect(
      parseNotionPackingCapture({
        ...capture,
        sourcePageId: '12345678-1234-1234-1234-1234567890ab'
      })
    ).toEqual(result);
    expect(result.template.categories.map((category) => category.name)).toEqual([
      'Before leaving',
      'General'
    ]);
    expect(result.template.categories[0]?.items.map((item) => item.label)).toEqual([
      '  Keep wording exactly  ',
      'Doors'
    ]);
  });

  it('rejects duplicate identities and invalid item state while allowing empty templates', () => {
    const template = parseNotionPackingCapture(capture).template;
    const category = template.categories[0]!;
    const item = category.items[0]!;
    expect(() => parsePackingTemplate({ ...template, categories: [category, category] })).toThrow();
    expect(() =>
      parsePackingTemplate({ ...template, categories: [{ ...category, items: [item, item] }] })
    ).toThrow();
    expect(() =>
      parsePackingTemplate({
        ...template,
        categories: [{ ...category, items: [{ ...item, optional: 'false' }] }]
      })
    ).toThrow();
    expect(() => parseNotionPackingCapture({ ...capture, sourcePageId: 'wrong' })).toThrow();
    expect(parsePackingTemplate({ name: 'Empty', categories: [] }).categories).toEqual([]);
  });
});
