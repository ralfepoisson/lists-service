import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';

import { PostgresPackingRepository } from '../adapters/postgres/PostgresPackingRepository.js';
import { parseNotionPackingCapture } from '../domain/PackingTemplateInput.js';

async function main(): Promise<void> {
  const [accountId, capturePath, expectedSha256, ...extra] = process.argv.slice(2);
  const databaseUrl = process.env['DATABASE_URL']?.trim();
  if (
    !accountId?.trim() ||
    accountId !== accountId.trim() ||
    !capturePath ||
    !expectedSha256 ||
    !/^[a-f0-9]{64}$/.test(expectedSha256) ||
    extra.length ||
    !databaseUrl
  ) {
    throw new Error(
      'Expected an explicit account, capture path, SHA-256, and configured database.'
    );
  }

  const bytes = await readFile(capturePath);
  const sha256 = createHash('sha256').update(bytes).digest('hex');
  if (sha256 !== expectedSha256) throw new Error('Capture integrity check failed.');

  const payload: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  const { sourceKey, template } = parseNotionPackingCapture(payload);
  const repository = new PostgresPackingRepository(databaseUrl);
  try {
    const result = await repository.importTemplate(accountId, sourceKey, template);
    process.stdout.write(
      JSON.stringify({
        templateId: result.template.id,
        revision: result.template.revision,
        created: result.created,
        retired: result.retired,
        sha256
      }) + '\n'
    );
  } finally {
    await repository.close();
  }
}

void main().catch(() => {
  console.error('Packing template import failed. Check the arguments, capture digest and schema.');
  process.exitCode = 1;
});
