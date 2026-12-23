import { SecretsManagerClient } from '@aws-sdk/client-secrets-manager';
import type { Skill } from 'ask-sdk-core';

import { AlexaSkillFactory } from '../adapters/alexa/AlexaSkillFactory.js';
import { JsonConsoleLogger } from '../adapters/observability/JsonConsoleLogger.js';
import type { RestApiController } from '../adapters/rest/RestApiController.js';
import { AwsSecretsManagerSecretProvider } from '../adapters/secrets/AwsSecretsManagerSecretProvider.js';
import { AlexaSpeechPresenter } from '../application/AlexaSpeechPresenter.js';
import type { ShoppingListService } from '../application/ShoppingListService.js';
import type { OperationalLogger } from '../application/ports/OperationalLogger.js';
import type { SecretProvider } from '../application/ports/SecretProvider.js';
import { AppConfig } from '../config/AppConfig.js';
import {
  RestControllerFactory,
  TenantTaskListServiceFactory,
  createTodoistManagement
} from './ApplicationFactories.js';

class CompositionDependencies {
  readonly config: AppConfig;
  readonly secrets: SecretProvider;
  readonly logger: OperationalLogger;

  constructor(environment: NodeJS.ProcessEnv, channel: 'rest' | 'alexa') {
    this.config =
      channel === 'rest'
        ? AppConfig.fromRestEnvironment(environment)
        : AppConfig.fromAlexaEnvironment(environment);
    this.secrets = new AwsSecretsManagerSecretProvider(new SecretsManagerClient({}));
    this.logger = new JsonConsoleLogger(this.config.logLevel);
  }

  async createTenantShoppingService(): Promise<ShoppingListService> {
    const tenant = this.config.tenantConnectionConfiguration();
    return (
      await new TenantTaskListServiceFactory(
        this.config,
        this.secrets,
        tenant.todoistTenantCatalogSecretArn,
        await createTodoistManagement(this.config, this.secrets)
      ).shoppingForTenant(tenant.life2AllowedAccountId)
    ).shoppingList;
  }
}

export class RestApplicationComposition {
  private constructor(
    readonly restController: RestApiController,
    readonly logger: OperationalLogger
  ) {}

  static async create(
    environment: NodeJS.ProcessEnv = process.env
  ): Promise<RestApplicationComposition> {
    const dependencies = new CompositionDependencies(environment, 'rest');
    const restController = await new RestControllerFactory(
      dependencies.config,
      dependencies.secrets
    ).create();
    return new RestApplicationComposition(restController, dependencies.logger);
  }
}

export class AlexaApplicationComposition {
  private constructor(
    readonly alexaSkill: Skill,
    readonly logger: OperationalLogger
  ) {}

  static async create(
    environment: NodeJS.ProcessEnv = process.env
  ): Promise<AlexaApplicationComposition> {
    const dependencies = new CompositionDependencies(environment, 'alexa');
    let service: Promise<ShoppingListService> | undefined;
    const loadService = (): Promise<ShoppingListService> =>
      (service ??= dependencies.createTenantShoppingService().catch((error: unknown) => {
        service = undefined;
        throw error;
      }));
    return new AlexaApplicationComposition(
      new AlexaSkillFactory(
        loadService,
        new AlexaSpeechPresenter(),
        dependencies.config.requiredAlexaSkillId()
      ).create(),
      dependencies.logger
    );
  }
}
