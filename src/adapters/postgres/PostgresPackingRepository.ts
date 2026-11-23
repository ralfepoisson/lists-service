import { createHash, randomUUID } from 'node:crypto';
import { Pool, type PoolClient } from 'pg';

import type {
  CreatePackingTrip,
  PackingRepository,
  PackingTemplateImport,
  SavedPackingTrip
} from '../../application/ports/PackingRepository.js';
import {
  parsePackingTemplate,
  parsePackingTripEdit,
  type PackingTemplateDraft,
  type PackingTripEdit
} from '../../domain/PackingTemplateInput.js';
import { PackingTrip, type PackingTemplateSnapshot } from '../../domain/PackingTrip.js';
import {
  PackingCreationConflictError,
  PackingRevisionConflictError,
  PackingTemplateUnavailableError,
  PackingTripUnavailableError,
  ValidationError
} from '../../domain/errors.js';

const TEMPLATE_COLUMNS = 'id, name, revision, categories';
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

  async listTemplates(accountId: string): Promise<readonly PackingTemplateSnapshot[]> {
    const { rows } = await this.pool.query<PackingTemplateSnapshot>(
      `SELECT ${TEMPLATE_COLUMNS} FROM packing_templates
       WHERE account_id = $1 AND deleted_at IS NULL ORDER BY lower(name), id`,
      [accountId]
    );
    return rows;
  }

  async findTemplate(accountId: string, id: string): Promise<PackingTemplateSnapshot | undefined> {
    const { rows } = await this.pool.query<PackingTemplateSnapshot>(
      `SELECT ${TEMPLATE_COLUMNS} FROM packing_templates
       WHERE account_id = $1 AND id = $2 AND deleted_at IS NULL`,
      [accountId, id]
    );
    return rows[0];
  }

  async createTemplate(
    accountId: string,
    input: PackingTemplateDraft
  ): Promise<PackingTemplateSnapshot> {
    const template = await this.insertTemplate(accountId, null, input);
    if (!template) throw new Error('Packing template creation receipt was not found');
    return template;
  }

  async duplicateTemplate(
    accountId: string,
    id: string,
    expectedRevision: number,
    name: string
  ): Promise<PackingTemplateSnapshot> {
    const { rows } = await this.pool.query<PackingTemplateSnapshot>(
      `INSERT INTO packing_templates (account_id, id, name, categories)
       SELECT account_id, $4, $5, categories FROM packing_templates
       WHERE account_id = $1 AND id = $2 AND revision = $3 AND deleted_at IS NULL
       RETURNING ${TEMPLATE_COLUMNS}`,
      [accountId, id, expectedRevision, randomUUID(), this.templateName(name)]
    );
    return rows[0] ?? this.templateUpdateFailure(accountId, id);
  }

  async updateTemplate(
    accountId: string,
    id: string,
    expectedRevision: number,
    input: PackingTemplateDraft
  ): Promise<PackingTemplateSnapshot> {
    const template = parsePackingTemplate(input);
    const { rows } = await this.pool.query<PackingTemplateSnapshot>(
      `UPDATE packing_templates
       SET name = $4, categories = $5::jsonb, revision = revision + 1, updated_at = now()
       WHERE account_id = $1 AND id = $2 AND revision = $3 AND deleted_at IS NULL
       RETURNING ${TEMPLATE_COLUMNS}`,
      [accountId, id, expectedRevision, template.name, JSON.stringify(template.categories)]
    );
    return rows[0] ?? this.templateUpdateFailure(accountId, id);
  }

  async retireTemplate(accountId: string, id: string, expectedRevision: number): Promise<void> {
    const result = await this.pool.query(
      `UPDATE packing_templates
       SET deleted_at = now(), updated_at = now(), revision = revision + 1
       WHERE account_id = $1 AND id = $2 AND revision = $3 AND deleted_at IS NULL`,
      [accountId, id, expectedRevision]
    );
    if (!result.rowCount) await this.templateUpdateFailure(accountId, id);
  }

  async importTemplate(
    accountId: string,
    sourceKey: string,
    input: PackingTemplateDraft
  ): Promise<PackingTemplateImport> {
    const inserted = await this.insertTemplate(accountId, sourceKey, input);
    if (inserted) return { template: inserted, created: true, retired: false };

    // Include tombstones so a repeated import never restores a deleted default.
    const { rows } = await this.pool.query<PackingTemplateSnapshot & { readonly retired: boolean }>(
      `SELECT ${TEMPLATE_COLUMNS}, (deleted_at IS NOT NULL) AS retired
       FROM packing_templates WHERE account_id = $1 AND source_key = $2`,
      [accountId, sourceKey]
    );
    if (!rows[0]) throw new Error('Packing template import receipt was not found');
    const { retired, ...template } = rows[0];
    return { template, created: false, retired };
  }

  private async insertTemplate(
    accountId: string,
    sourceKey: string | null,
    input: PackingTemplateDraft
  ): Promise<PackingTemplateSnapshot | undefined> {
    const template = parsePackingTemplate(input);
    const { rows } = await this.pool.query<PackingTemplateSnapshot>(
      `INSERT INTO packing_templates (account_id, id, name, categories, source_key)
       VALUES ($1, $2, $3, $4::jsonb, $5)
       ON CONFLICT (account_id, source_key) DO NOTHING
       RETURNING ${TEMPLATE_COLUMNS}`,
      [accountId, randomUUID(), template.name, JSON.stringify(template.categories), sourceKey]
    );
    return rows[0];
  }

  private templateName(value: string): string {
    const name = value.trim();
    if (!name || name.length > 160)
      throw new ValidationError('Packing template name must contain 1 to 160 characters.');
    return name;
  }

  private async templateUpdateFailure(accountId: string, id: string): Promise<never> {
    if (!(await this.findTemplate(accountId, id))) throw new PackingTemplateUnavailableError();
    throw new PackingRevisionConflictError();
  }

  async findTrip(accountId: string, id: string): Promise<SavedPackingTrip | undefined> {
    const { rows } = await this.pool.query<TripRow>(
      `SELECT ${TRIP_COLUMNS} FROM packing_trips
       WHERE account_id = $1 AND id = $2 AND deleted_at IS NULL`,
      [accountId, id]
    );
    return rows[0] && this.toSavedTrip(rows[0]);
  }

  async listTrips(accountId: string): Promise<readonly SavedPackingTrip[]> {
    const { rows } = await this.pool.query<TripRow>(
      `SELECT ${TRIP_COLUMNS} FROM packing_trips
       WHERE account_id = $1 AND deleted_at IS NULL ORDER BY created_at DESC, id`,
      [accountId]
    );
    return rows.map((row) => this.toSavedTrip(row));
  }

  async updateTrip(
    accountId: string,
    id: string,
    expectedRevision: number,
    input: PackingTripEdit
  ): Promise<SavedPackingTrip> {
    const edit = parsePackingTripEdit(input);
    return this.withTripForUpdate(accountId, id, async (client, current) => {
      if (current.deletedAt) throw new PackingTripUnavailableError();
      if (current.revision !== expectedRevision) throw new PackingRevisionConflictError();
      return this.saveTripEdit(client, accountId, id, edit);
    });
  }

  async setTripItemChecked(
    accountId: string,
    id: string,
    expectedRevision: number,
    categoryId: string,
    itemId: string,
    checked: boolean
  ): Promise<SavedPackingTrip> {
    return this.withTripForUpdate(accountId, id, async (client, current) => {
      if (current.deletedAt) throw new PackingTripUnavailableError();
      const trip = PackingTrip.restore(current);
      const next = trip.withItemChecked(categoryId, itemId, checked);
      if (next === trip) return current;
      if (current.revision !== expectedRevision) throw new PackingRevisionConflictError();
      return this.saveTripEdit(client, accountId, id, { ...current, categories: next.categories });
    });
  }

  async retireTrip(
    accountId: string,
    id: string,
    expectedRevision: number
  ): Promise<SavedPackingTrip> {
    return this.withTripForUpdate(accountId, id, async (client, current) => {
      if (current.deletedAt) {
        if (current.revision === expectedRevision + 1) return current;
        throw new PackingTripUnavailableError();
      }
      if (current.revision !== expectedRevision) throw new PackingRevisionConflictError();
      const { rows } = await client.query<TripRow>(
        `UPDATE packing_trips SET deleted_at = now(), updated_at = now(), revision = revision + 1
         WHERE account_id = $1 AND id = $2 RETURNING ${TRIP_COLUMNS}`,
        [accountId, id]
      );
      return this.toSavedTrip(rows[0]!);
    });
  }

  private async withTripForUpdate(
    accountId: string,
    id: string,
    change: (client: PoolClient, current: SavedPackingTrip) => Promise<SavedPackingTrip>
  ): Promise<SavedPackingTrip> {
    const client = await this.pool.connect();
    try {
      await client.query('BEGIN');
      const { rows } = await client.query<TripRow>(
        `SELECT ${TRIP_COLUMNS} FROM packing_trips WHERE account_id = $1 AND id = $2 FOR UPDATE`,
        [accountId, id]
      );
      if (!rows[0]) throw new PackingTripUnavailableError();
      const trip = await change(client, this.toSavedTrip(rows[0]));
      await client.query('COMMIT');
      return trip;
    } catch (error) {
      await client.query('ROLLBACK');
      throw error;
    } finally {
      client.release();
    }
  }

  private async saveTripEdit(
    client: PoolClient,
    accountId: string,
    id: string,
    edit: PackingTripEdit
  ): Promise<SavedPackingTrip> {
    const { rows } = await client.query<TripRow>(
      `UPDATE packing_trips SET
         name = $3, categories = $4::jsonb, starts_on = $5, ends_on = $6,
         revision = revision + 1, updated_at = now()
       WHERE account_id = $1 AND id = $2 RETURNING ${TRIP_COLUMNS}`,
      [
        accountId,
        id,
        edit.name,
        JSON.stringify(edit.categories),
        edit.startsOn ?? null,
        edit.endsOn ?? null
      ]
    );
    return this.toSavedTrip(rows[0]!);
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
