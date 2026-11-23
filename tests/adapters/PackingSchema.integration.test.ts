import { readFile } from 'node:fs/promises';
import { Client } from 'pg';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

const databaseUrl = process.env['LISTS_TEST_DATABASE_URL'];

describe.skipIf(!databaseUrl)('packing templates and trips on disposable PostgreSQL', () => {
  const database = new Client({ connectionString: databaseUrl });
  const template = 'bc447826-8534-4847-b6e5-2fe838c42710';
  const trip = '0728a805-01a1-470c-b4b2-d582e981a625';
  const creation = 'f54046a3-4ee9-4407-b698-a7a61bb3385a';
  const otherTrip = '07fd7023-9eb3-4b89-a836-f1eab5d4cb67';
  const digest = '0'.repeat(64);

  beforeAll(async () => {
    await database.connect();
    await database.query('BEGIN');
    await database.query('CREATE SCHEMA packing_schema_acceptance');
    await database.query('SET LOCAL search_path TO packing_schema_acceptance');
    await database.query(await readFile('migrations/010_packing_lists.sql', 'utf8'));
    await database.query(
      `INSERT INTO packing_templates (account_id, id, name, revision, categories, source_key)
       VALUES ('owner-a', $1, 'Standard', 3, '[]', 'notion/standard')`,
      [template]
    );
    await database.query(
      `INSERT INTO packing_trips
         (account_id, id, name, template_id, template_revision, template_name, categories,
          creation_key, creation_request_sha256)
       VALUES ('owner-a', $1, 'Winter trip', $2, 3, 'Standard',
               '[{"id":"one","items":[{"id":"item","checked":false}]}]', $3, $4)`,
      [trip, template, creation, digest]
    );
  });

  afterAll(async () => {
    await database.query('ROLLBACK');
    await database.end();
  });

  it('keeps template revision and a separate trip snapshot through template edits and soft deletion', async () => {
    await database.query(
      `UPDATE packing_templates
       SET name = 'Revised', revision = 4, deleted_at = now()
       WHERE account_id = 'owner-a' AND id = $1`,
      [template]
    );
    expect(
      (
        await database.query(
          'SELECT template_revision, template_name, categories FROM packing_trips WHERE account_id = $1 AND id = $2',
          ['owner-a', trip]
        )
      ).rows
    ).toEqual([
      {
        template_revision: 3,
        template_name: 'Standard',
        categories: [{ id: 'one', items: [{ id: 'item', checked: false }] }]
      }
    ]);
  });

  it('rejects cross-owner references and duplicate seed or creation identities', async () => {
    const reject = async (sql: string, values: readonly string[], code: string): Promise<void> => {
      await database.query('SAVEPOINT expected_rejection');
      try {
        await expect(database.query(sql, [...values])).rejects.toMatchObject({ code });
      } finally {
        await database.query('ROLLBACK TO SAVEPOINT expected_rejection');
        await database.query('RELEASE SAVEPOINT expected_rejection');
      }
    };
    const newTrip = `INSERT INTO packing_trips
      (account_id, id, name, template_id, template_revision, template_name,
       categories, creation_key, creation_request_sha256)
      VALUES ($1, $2, 'Retry', $3, 3, 'Standard', '[]', $4, $5)`;
    await reject(newTrip, ['owner-b', otherTrip, template, creation, digest], '23503');
    await reject(newTrip, ['owner-a', otherTrip, template, creation, digest], '23505');
    await reject(
      `INSERT INTO packing_templates (account_id, id, name, categories, source_key)
       VALUES ('owner-a', $1, 'Duplicate', '[]', 'notion/standard')`,
      [otherTrip],
      '23505'
    );
  });
});
