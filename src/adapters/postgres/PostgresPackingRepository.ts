import { createHash, randomUUID } from 'node:crypto';
import { Pool, type PoolClient } from 'pg';

import type {
  CreatePackingTrip,
  PackingRepository,
  SavedPackingTrip
} from '../../application/ports/PackingRepository.js';
import { PackingTrip, type PackingTemplateSnapshot } from '../../domain/PackingTrip.js';
import {
  PackingCreationConflictError,
  PackingTemplateUnavailableError
} from '../../domain/errors.js';

const TRIP_COLUMNS =
  'id, name, revision, template_id, template_revision, template_name, categories, ' +
  'starts_on::text AS starts_on, ends_on::text AS ends_on, creation_request_sha256, deleted_at';

interface TripRow {
  readonly id: string;
  readonly name: string;
  readonly revision: number;
  readonly template_id: string;
  readonly template_revision: number;
  readonly template_name: string;
  readonly categories: SavedPackingTrip['categories'];
  readonly starts_on: string | null;
  readonly ends_on: string | null;
  readonly creation_request_sha256: string;
  readonly deleted_at: Date | null;
}

export class PostgresPackingRepository implements PackingRepository {
  private readonly pool: Pool;

  constructor(databaseUrl: string) {
    this.pool = new Pool({ connectionString: databaseUrl });
  }

  async close(): Promise<void> {
    await this.pool.end();
  }

  async findTrip(accountId: string, id: string): Promise<SavedPackingTrip | undefined> {
    const { rows } = await this.pool.query<TripRow>(
      `SELECT ${TRIP_COLUMNS} FROM packing_trips
       WHERE account_id = $1 AND id = $2 AND deleted_at IS NULL`,
      [accountId, id]
    );
    return rows[0] && this.toSavedTrip(rows[0]);
  }

  async createTrip(accountId: string, input: CreatePackingTrip): Promise<SavedPackingTrip> {
    const name = input.name.trim();
    const startsOn = input.startsOn ?? null;
    const endsOn = input.endsOn ?? null;
    const requestHash = createHash('sha256')
      .update(JSON.stringify([input.templateId, name, startsOn, endsOn]))
      .digest('hex');
    const client = await this.pool.connect();
    try {
      await client.query('BEGIN ISOLATION LEVEL READ COMMITTED');
      const existing = await this.findReplay(client, accountId, input.creationKey, requestHash);
      const trip =
        existing ??
        (await this.insertTrip(client, accountId, input, name, startsOn, endsOn, requestHash));
      await client.query('COMMIT');
      return this.toSavedTrip(trip);
    } catch (error) {
      await client.query('ROLLBACK');
      throw error;
    } finally {
      client.release();
    }
  }

  private async insertTrip(
    client: PoolClient,
    accountId: string,
    input: CreatePackingTrip,
    name: string,
    startsOn: string | null,
    endsOn: string | null,
    requestHash: string
  ): Promise<TripRow> {
    const { rows: templates } = await client.query<PackingTemplateSnapshot>(
      `SELECT id, name, revision, categories FROM packing_templates
       WHERE account_id = $1 AND id = $2 AND deleted_at IS NULL FOR SHARE`,
      [accountId, input.templateId]
    );
    const template = templates[0];
    if (!template) {
      // A retry can race a successful create and subsequent template deletion.
      const prior = await this.findReplay(client, accountId, input.creationKey, requestHash);
      if (prior) return prior;
      throw new PackingTemplateUnavailableError();
    }
    const trip = PackingTrip.fromTemplate({ id: randomUUID(), name }, template);
    const { rows: inserted } = await client.query<TripRow>(
      `INSERT INTO packing_trips
         (account_id, id, name, template_id, template_revision, template_name,
          categories, starts_on, ends_on, creation_key, creation_request_sha256)
       VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9, $10, $11)
       ON CONFLICT (account_id, creation_key) DO NOTHING
       RETURNING ${TRIP_COLUMNS}`,
      [
        accountId,
        trip.id,
        trip.name,
        trip.template.id,
        trip.template.revision,
        trip.template.name,
        JSON.stringify(trip.categories),
        startsOn,
        endsOn,
        input.creationKey,
        requestHash
      ]
    );
    if (inserted[0]) return inserted[0];

    // A separate READ COMMITTED statement sees the committed winner.
    const prior = await this.findReplay(client, accountId, input.creationKey, requestHash);
    if (!prior) throw new Error('Packing trip creation receipt was not found');
    return prior;
  }

  private async findReplay(
    client: PoolClient,
    accountId: string,
    creationKey: string,
    requestHash: string
  ): Promise<TripRow | undefined> {
    const { rows } = await client.query<TripRow>(
      `SELECT ${TRIP_COLUMNS} FROM packing_trips WHERE account_id = $1 AND creation_key = $2`,
      [accountId, creationKey]
    );
    const row = rows[0];
    if (row && row.creation_request_sha256 !== requestHash)
      throw new PackingCreationConflictError();
    return row;
  }

  private toSavedTrip(row: TripRow): SavedPackingTrip {
    return {
      id: row.id,
      name: row.name,
      revision: row.revision,
      template: { id: row.template_id, name: row.template_name, revision: row.template_revision },
      categories: row.categories,
      startsOn: row.starts_on,
      endsOn: row.ends_on,
      deletedAt: row.deleted_at
    };
  }
}
