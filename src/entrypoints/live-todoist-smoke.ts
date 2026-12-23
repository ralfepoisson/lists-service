import { SecretsManagerClient } from '@aws-sdk/client-secrets-manager';

import { AwsSecretsManagerSecretProvider } from '../adapters/secrets/AwsSecretsManagerSecretProvider.js';
import { FetchHttpTransport } from '../adapters/todoist/FetchHttpTransport.js';
import { TimerSleeper } from '../adapters/todoist/ports/Sleeper.js';
import { TodoistClient } from '../adapters/todoist/TodoistClient.js';
import { TodoistShoppingListRepository } from '../adapters/todoist/TodoistShoppingListRepository.js';
import { ConfigurationError } from '../domain/errors.js';

class LiveTodoistSmokeTest {
  async run(environment: NodeJS.ProcessEnv): Promise<void> {
    if (environment['LIFE2_RUN_LIVE_TODOIST_SMOKE'] !== '1') {
      throw new ConfigurationError(
        'Set LIFE2_RUN_LIVE_TODOIST_SMOKE=1 to authorize the real Todoist smoke test.'
      );
    }
    const tokenSecretArn = this.requireValue(environment, 'TODOIST_TOKEN_SECRET_ARN');
    const projectId = this.requireValue(environment, 'TODOIST_LIVE_TEST_PROJECT_ID');
    const token = await new AwsSecretsManagerSecretProvider(new SecretsManagerClient({})).getSecret(
      tokenSecretArn
    );
    const repository = new TodoistShoppingListRepository(
      new TodoistClient({
        baseUrl: environment['TODOIST_API_BASE_URL'] ?? 'https://api.todoist.com/api/v1',
        token,
        transport: new FetchHttpTransport(),
        sleeper: new TimerSleeper(),
        maximumAttempts: 3,
        timeoutMilliseconds: 10_000
      }),
      projectId,
      1
    );
    if (!(await repository.isReady()))
      throw new Error('Configured Todoist shopping project did not pass read-only readiness.');
    process.stdout.write('Real Todoist configured project read-only readiness passed.\n');
  }

  private requireValue(environment: NodeJS.ProcessEnv, name: string): string {
    const value = environment[name]?.trim();
    if (value === undefined || value.length === 0) {
      throw new ConfigurationError(`${name} must be configured.`);
    }
    return value;
  }
}

await new LiveTodoistSmokeTest().run(process.env);
