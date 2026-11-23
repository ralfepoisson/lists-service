import type { PackingTemplateDraft, PackingTripEdit } from '../../domain/PackingTemplateInput.js';
import type { PackingTemplateSnapshot, PackingTrip } from '../../domain/PackingTrip.js';

export interface CreatePackingTrip {
  readonly creationKey: string;
  readonly templateId: string;
  readonly name: string;
  readonly startsOn?: string;
  readonly endsOn?: string;
}

export interface SavedPackingTrip {
  readonly id: string;
  readonly name: string;
  readonly revision: number;
  readonly template: PackingTrip['template'];
  readonly categories: PackingTrip['categories'];
  readonly startsOn: string | null;
  readonly endsOn: string | null;
  readonly deletedAt: Date | null;
}

export interface PackingTemplateImport {
  readonly template: PackingTemplateSnapshot;
  readonly created: boolean;
  readonly retired: boolean;
}

export interface PackingRepository {
  createTemplate(accountId: string, input: PackingTemplateDraft): Promise<PackingTemplateSnapshot>;
  findTemplate(accountId: string, id: string): Promise<PackingTemplateSnapshot | undefined>;
  listTemplates(accountId: string): Promise<readonly PackingTemplateSnapshot[]>;
  duplicateTemplate(
    accountId: string,
    id: string,
    expectedRevision: number,
    name: string
  ): Promise<PackingTemplateSnapshot>;
  updateTemplate(
    accountId: string,
    id: string,
    expectedRevision: number,
    input: PackingTemplateDraft
  ): Promise<PackingTemplateSnapshot>;
  retireTemplate(accountId: string, id: string, expectedRevision: number): Promise<void>;
  importTemplate(
    accountId: string,
    sourceKey: string,
    input: PackingTemplateDraft
  ): Promise<PackingTemplateImport>;

  createTrip(accountId: string, input: CreatePackingTrip): Promise<SavedPackingTrip>;
  listTrips(accountId: string): Promise<readonly SavedPackingTrip[]>;
  updateTrip(
    accountId: string,
    id: string,
    expectedRevision: number,
    input: PackingTripEdit
  ): Promise<SavedPackingTrip>;
  setTripItemChecked(
    accountId: string,
    id: string,
    expectedRevision: number,
    categoryId: string,
    itemId: string,
    checked: boolean
  ): Promise<SavedPackingTrip>;
  retireTrip(accountId: string, id: string, expectedRevision: number): Promise<SavedPackingTrip>;
  findTrip(accountId: string, id: string): Promise<SavedPackingTrip | undefined>;
}
