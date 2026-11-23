import { PackingTripItemNotFoundError } from './errors.js';

interface PackingItem {
  readonly id: string;
  readonly label: string;
  readonly optional: boolean;
}

interface PackingCategory<Item extends PackingItem = PackingItem> {
  readonly id: string;
  readonly name: string;
  readonly items: readonly Item[];
}

type TripItem = PackingItem & { readonly checked: boolean };
type TemplateReference = { readonly id: string; readonly name: string; readonly revision: number };
type ProgressCount = { readonly checked: number; readonly total: number };

export interface PackingTemplateSnapshot extends TemplateReference {
  readonly categories: readonly PackingCategory[];
}

export class PackingTrip {
  private constructor(
    readonly id: string,
    readonly name: string,
    readonly template: TemplateReference,
    readonly categories: readonly PackingCategory<TripItem>[]
  ) {}

  static fromTemplate(
    trip: { readonly id: string; readonly name: string },
    source: PackingTemplateSnapshot
  ): PackingTrip {
    const name = trip.name.trim();
    if (!name) {
      throw new Error('Trip name is required');
    }

    return new PackingTrip(
      trip.id,
      name,
      { id: source.id, name: source.name, revision: source.revision },
      source.categories.map((category) => ({
        id: category.id,
        name: category.name,
        items: category.items.map((item) => ({
          id: item.id,
          label: item.label,
          optional: item.optional,
          checked: false
        }))
      }))
    );
  }

  static restore(trip: Pick<PackingTrip, 'id' | 'name' | 'template' | 'categories'>): PackingTrip {
    return new PackingTrip(trip.id, trip.name, trip.template, trip.categories);
  }

  withItemChecked(categoryId: string, itemId: string, checked: boolean): PackingTrip {
    const category = this.categories.find((entry) => entry.id === categoryId);
    const item = category?.items.find((entry) => entry.id === itemId);
    if (!category || !item) {
      throw new PackingTripItemNotFoundError();
    }
    if (item.checked === checked) {
      return this;
    }

    return new PackingTrip(
      this.id,
      this.name,
      this.template,
      this.categories.map((entry) =>
        entry === category
          ? {
              ...entry,
              items: entry.items.map((value) => (value === item ? { ...value, checked } : value))
            }
          : entry
      )
    );
  }

  progress(): ProgressCount & { readonly categories: readonly (ProgressCount & { id: string })[] } {
    const categories = this.categories.map((category) => ({
      id: category.id,
      checked: category.items.filter((item) => item.checked).length,
      total: category.items.length
    }));
    return {
      checked: categories.reduce((count, category) => count + category.checked, 0),
      total: categories.reduce((count, category) => count + category.total, 0),
      categories
    };
  }
}
