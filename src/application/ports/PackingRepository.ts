import type { PackingTrip } from '../../domain/PackingTrip.js';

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

export interface PackingRepository {
  createTrip(accountId: string, input: CreatePackingTrip): Promise<SavedPackingTrip>;
  findTrip(accountId: string, id: string): Promise<SavedPackingTrip | undefined>;
}
