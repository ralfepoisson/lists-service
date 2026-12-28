import { describe, expect, it, vi } from 'vitest';

import {
  RestApiController,
  type RestRequest,
  type RestResponse
} from '../../src/adapters/rest/RestApiController.js';
import type {
  RestAuthenticator,
  RestPrincipal
} from '../../src/adapters/rest/RestBearerAuthenticator.js';
import { PostgresPackingRepository } from '../../src/adapters/postgres/PostgresPackingRepository.js';
import { ShoppingListService } from '../../src/application/ShoppingListService.js';
import { LoopService } from '../../src/application/LoopService.js';
import { TaskListService } from '../../src/application/TaskListService.js';
import type { TodoistConnectionStatus } from '../../src/application/ports/TenantTaskListServiceProvider.js';
import { ShoppingListPrintService } from '../../src/application/ShoppingListPrintService.js';
import { PdfKitShoppingListRenderer } from '../../src/adapters/pdf/PdfKitShoppingListRenderer.js';
import { ShoppingListItem } from '../../src/domain/ShoppingListItem.js';
import { InMemoryShoppingListRepository } from '../support/InMemoryShoppingListRepository.js';
import { InMemoryTaskListRepository } from '../support/InMemoryTaskListRepository.js';
import { InMemoryLoopRepository } from '../support/InMemoryLoopRepository.js';
import { TagService } from '../../src/application/TagService.js';
import { InMemoryTagRepository } from '../support/InMemoryTagRepository.js';

class FixtureAuthenticator implements RestAuthenticator {
  authenticate(header: string | undefined): RestPrincipal | undefined {
    if (header === 'Bearer email-agent' || header === 'Bearer email-agent-no-scope') {
      return {
        authMethod: 'life2',
        accountId: 'account-123',
        sub: 'user-123',
        email: 'user@example.com',
        applicationId: 'life2-email-agents',
        scope: header === 'Bearer email-agent' ? 'life2:task-dispatch' : 'life2:read'
      };
    }
    if (header === 'Bearer calendar-agent') {
      return {
        authMethod: 'life2',
        accountId: 'account-123',
        sub: 'user-123',
        email: 'user@example.com',
        applicationId: 'life2-calendar-triage',
        scope: 'life2:calendar-context life2:calendar-triage',
        calendarTriageEventId: '0e177595-84c1-43a9-a708-5a39d72763bd',
        calendarTriageJobId: '380bac5b-4b44-4654-9a03-ce50c5565a74'
      } as RestPrincipal;
    }
    if (header === 'Bearer rest-secret') {
      return { authMethod: 'automation', accountId: 'account-123' };
    }
    if (header === 'Bearer life2-tenant') {
      return {
        authMethod: 'life2',
        accountId: 'account-123',
        sub: 'user-123',
        email: 'user@example.com'
      };
    }
    if (header === 'Bearer life2-other') {
      return {
        authMethod: 'life2',
        accountId: 'account-456',
        sub: 'user-456',
        email: 'other@example.com'
      };
    }
    return undefined;
  }
}

class RestControllerFixture {
  readonly repository = new InMemoryShoppingListRepository([
    new ShoppingListItem('1', 'milk', false),
    new ShoppingListItem('2', 'bread', true)
  ]);
  readonly otherRepository = new InMemoryShoppingListRepository([
    new ShoppingListItem('other-1', 'tenant-b-item', false)
  ]);
  readonly taskListRepository = new InMemoryTaskListRepository();
  readonly taskListService = new TaskListService(this.taskListRepository);
  readonly loopService = new LoopService(
    new InMemoryLoopRepository(),
    () => 'loop-1',
    () => new Date('2026-09-30T12:00:00.000Z')
  );
  readonly tagService = new TagService(new InMemoryTagRepository());
  readonly requestedTenantIds: string[] = [];
  heartbeatHealthy = true;
  readonly controller = this.createController();

  createController(packing?: PostgresPackingRepository): RestApiController {
    return new RestApiController(
      new FixtureAuthenticator(),
      {
        connectionStatus: async (accountId): Promise<TodoistConnectionStatus> => ({
          status: ['account-123', 'account-456'].includes(accountId)
            ? 'connected'
            : 'not_connected',
          canManageConnection: false
        }),
        forTenant: async (accountId): Promise<TaskListService> => {
          this.requestedTenantIds.push(accountId);
          return this.taskListService;
        },
        shoppingForTenant: async (
          accountId
        ): Promise<{
          readonly shoppingList: ShoppingListService;
          readonly printService: ShoppingListPrintService;
        }> => {
          this.requestedTenantIds.push(accountId);
          const shoppingList = new ShoppingListService(
            accountId === 'account-456' ? this.otherRepository : this.repository
          );
          return {
            shoppingList,
            printService: new ShoppingListPrintService(
              shoppingList,
              new PdfKitShoppingListRenderer(),
              () => new Date('2026-08-17T08:30:00.000Z')
            )
          };
        }
      },
      this.loopService,
      this.tagService,
      async () => {
        this.requestedTenantIds.push('account-123');
        return this.heartbeatHealthy && (await new ShoppingListService(this.repository).isReady());
      },
      undefined,
      packing
    );
  }

  request(overrides: Partial<RestRequest>): RestRequest {
    return {
      method: 'GET',
      path: '/health',
      headers: {},
      query: {},
      requestId: 'request-1',
      ...overrides
    };
  }
}

describe('RestApiController', () => {
  it('limits Packing Lists to the signed-in account and validates writes before storage', async () => {
    const fixture = new RestControllerFixture();
    const repository = new PostgresPackingRepository('postgresql://unused');
    const list = vi.spyOn(repository, 'listTemplates').mockResolvedValue([]);
    const controller = fixture.createController(repository);
    const path = '/v1/packing/templates';
    const headers = { authorization: 'Bearer life2-tenant' };
    const response = await controller.handle(
      fixture.request({ path, headers, query: { accountId: 'account-456' } })
    );
    expect(response.statusCode).toBe(200);
    expect(list).toHaveBeenCalledExactlyOnceWith('account-123');
    expect(
      (
        await controller.handle(
          fixture.request({ path, headers: { authorization: 'Bearer rest-secret' } })
        )
      ).statusCode
    ).toBe(403);
    expect(
      (
        await controller.handle(
          fixture.request({
            method: 'POST',
            path,
            headers,
            body: JSON.stringify({ accountId: 'account-456', name: 'Template', categories: [] })
          })
        )
      ).statusCode
    ).toBe(400);
    expect(
      (
        await controller.handle(
          fixture.request({
            method: 'DELETE',
            path: path + '/00000000-0000-4000-8000-000000000001',
            headers: { ...headers, 'if-match': '1' }
          })
        )
      ).statusCode
    ).toBe(400);
    await repository.close();
  });

  it('permits the application browser preflight without bypassing bearer authentication', async () => {
    const fixture = new RestControllerFixture();
    const origin = 'https://app.life-sqrd.com';
    const headers = {
      origin,
      'access-control-request-method': 'GET',
      'access-control-request-headers': 'Authorization, Content-Type'
    };
    const preflight = await fixture.controller.handle(
      fixture.request({ method: 'OPTIONS', path: '/v1/loops', headers })
    );
    expect(preflight.statusCode).toBe(204);
    expect(preflight.headers['access-control-allow-origin']).toBe(origin);
    expect(preflight.headers['access-control-allow-headers']).toBe(
      'Authorization, Content-Type, If-Match, X-Confirm-Destructive-Action'
    );
    expect(preflight.headers['access-control-allow-credentials']).toBeUndefined();
    const unauthorized = await fixture.controller.handle(
      fixture.request({ path: '/v1/loops', headers: { origin } })
    );
    expect(unauthorized.statusCode).toBe(401);
    expect(unauthorized.headers['access-control-allow-origin']).toBe(origin);
    const authorized = await fixture.controller.handle(
      fixture.request({
        path: '/v1/loops',
        headers: { origin, authorization: 'Bearer life2-tenant' }
      })
    );
    expect(authorized.statusCode).toBe(200);
    expect(authorized.headers['access-control-allow-origin']).toBe(origin);
    expect(authorized.headers['vary']).toBe('Origin');
    for (const rejected of [
      { ...headers, origin: 'https://untrusted.example' },
      { ...headers, 'access-control-request-method': 'TRACE' },
      { ...headers, 'access-control-request-headers': 'X-Admin' }
    ]) {
      const result = await fixture.controller.handle(
        fixture.request({ method: 'OPTIONS', path: '/v1/loops', headers: rejected })
      );
      expect(result.statusCode).toBe(403);
      expect(result.headers['access-control-allow-origin']).toBeUndefined();
    }
  });
  it('supports profile comments with verified attribution and rejects foreign, closed and forged writes', async () => {
    const fixture = new RestControllerFixture();
    const request = (
      method: string,
      path: string,
      body?: unknown,
      authorization = 'Bearer life2-tenant'
    ): Promise<RestResponse> =>
      fixture.controller.handle(
        fixture.request({
          method,
          path,
          headers: { authorization },
          ...(body === undefined ? {} : { body: JSON.stringify(body) })
        })
      );
    await request('POST', '/v1/loops', { title: 'Follow up', outcome: 'Done' });
    const created = await request('POST', '/v1/loops/loop-1/comments', {
      content: '  Progress update  '
    });
    expect(created.statusCode).toBe(201);
    expect(JSON.parse(created.body).data).toMatchObject({
      loopId: 'loop-1',
      content: 'Progress update',
      authorSub: 'user-123',
      authorEmail: 'user@example.com',
      createdAt: '2026-09-30T12:00:00.000Z'
    });
    const stored = await request('GET', '/v1/loops/loop-1/comments');
    expect(JSON.parse(stored.body).data).toEqual([JSON.parse(created.body).data]);
    expect(
      (await request('GET', '/v1/loops/loop-1/comments', undefined, 'Bearer life2-other'))
        .statusCode
    ).toBe(404);
    expect(
      (
        await request(
          'POST',
          '/v1/loops/loop-1/comments',
          { content: 'Foreign' },
          'Bearer life2-other'
        )
      ).statusCode
    ).toBe(404);
    expect(
      (await request('GET', '/v1/loops/loop-1/comments', undefined, 'Bearer rest-secret'))
        .statusCode
    ).toBe(403);
    for (const body of [
      { content: ' ' },
      { content: 'x'.repeat(4_001) },
      { content: 12 },
      { content: 'Valid', authorSub: 'forged' },
      { content: 'Valid', authorEmail: 'forged@example.com' },
      { content: 'Valid', accountId: 'other' }
    ]) {
      expect((await request('POST', '/v1/loops/loop-1/comments', body)).statusCode).toBe(400);
    }
    await request('POST', '/v1/loops/loop-1/close', { confirmed: true });
    expect(
      (await request('POST', '/v1/loops/loop-1/comments', { content: 'Late' })).statusCode
    ).toBe(409);
    expect(JSON.parse((await request('GET', '/v1/loops/loop-1/comments')).body).data).toEqual([
      JSON.parse(created.body).data
    ]);
  });

  it('creates and lists account-scoped loops only for a Life2 principal', async () => {
    const fixture = new RestControllerFixture();

    const create = await fixture.controller.handle(
      fixture.request({
        method: 'POST',
        path: '/v1/loops',
        headers: { authorization: 'Bearer life2-tenant' },
        body: JSON.stringify({
          title: 'Car service',
          outcome: 'The car has been serviced.',
          relatedRecords: [{ kind: 'task', recordId: 'task-7', label: 'Book service' }]
        })
      })
    );
    expect(create.statusCode).toBe(201);
    expect(JSON.parse(create.body).data).toEqual({
      id: 'loop-1',
      version: 1,
      title: 'Car service',
      description: undefined,
      priority: 'medium',
      outcome: 'The car has been serviced.',
      dueDate: undefined,
      status: 'open',
      relatedRecords: [{ kind: 'task', recordId: 'task-7', label: 'Book service' }],
      createdAt: '2026-09-30T12:00:00.000Z',
      updatedAt: '2026-09-30T12:00:00.000Z',
      closedAt: undefined
    });

    const list = await fixture.controller.handle(
      fixture.request({
        path: '/v1/loops',
        headers: { authorization: 'Bearer life2-tenant' }
      })
    );
    expect(JSON.parse(list.body).data).toHaveLength(1);

    const automation = await fixture.controller.handle(
      fixture.request({
        method: 'POST',
        path: '/v1/loops',
        headers: { authorization: 'Bearer rest-secret' },
        body: JSON.stringify({ title: 'Nope', outcome: 'Nope' })
      })
    );
    expect(automation.statusCode).toBe(403);
  });

  it('creates tenant-owned tags, assigns multiple tags to an owned Loop, and leaves other tenants empty', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer life2-tenant' };
    const request = (
      method: string,
      path: string,
      body?: unknown,
      query: Record<string, string> = {}
    ): Promise<RestResponse> =>
      fixture.controller.handle(
        fixture.request({
          method,
          path,
          headers,
          query,
          ...(body === undefined ? {} : { body: JSON.stringify(body) })
        })
      );
    await request('POST', '/v1/loops', { title: 'Care plan', outcome: 'The plan is agreed.' });
    const first = await request('POST', '/v1/tags', { name: '  Family  planning ' });
    const second = await request('POST', '/v1/tags', { name: 'Health' });
    expect(first.statusCode).toBe(201);
    expect(
      (await request('POST', '/v1/loops/loop-1/tags', { tagId: JSON.parse(first.body).data.id }))
        .statusCode
    ).toBe(200);
    await request('POST', '/v1/loops/loop-1/tags', { tagId: JSON.parse(second.body).data.id });
    expect(
      JSON.parse((await request('GET', '/v1/loops/loop-1/tags')).body).data.map(
        (tag: { name: string }) => tag.name
      )
    ).toEqual(['Family planning', 'Health']);
    expect(
      JSON.parse((await request('GET', `/v1/tags/${JSON.parse(first.body).data.id}/loops`)).body)
        .data
    ).toEqual([{ kind: 'loop', id: 'loop-1', label: 'Care plan', status: 'open' }]);
    expect(
      (
        await fixture.controller.handle(
          fixture.request({
            path: '/v1/loops/loop-1/tags',
            headers: { authorization: 'Bearer life2-other' }
          })
        )
      ).statusCode
    ).toBe(404);
  });

  it('validates tenant task ownership before assigning a tag and makes removal assignment-local', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer life2-tenant' };
    const request = (
      method: string,
      path: string,
      body?: unknown,
      query: Record<string, string> = {}
    ): Promise<RestResponse> =>
      fixture.controller.handle(
        fixture.request({
          method,
          path,
          headers,
          query,
          ...(body === undefined ? {} : { body: JSON.stringify(body) })
        })
      );
    const tag = JSON.parse((await request('POST', '/v1/tags', { name: 'Errands' })).body).data;
    expect(
      (await request('POST', '/v1/task-lists/list-1/tasks/task-1/tags', { tagId: tag.id }))
        .statusCode
    ).toBe(200);
    expect(JSON.parse((await request('GET', `/v1/tags/${tag.id}/tasks`)).body).data).toEqual([
      { kind: 'task', id: 'task-1', listId: 'list-1', label: 'Milk', isCompleted: false }
    ]);
    expect(
      (await request('POST', '/v1/task-lists/list-2/tasks/task-1/tags', { tagId: tag.id }))
        .statusCode
    ).toBe(400);
    expect(
      (
        await request('DELETE', '/v1/task-lists/list-1/tasks/task-1/tags', undefined, {
          tagId: tag.id
        })
      ).statusCode
    ).toBe(400);
    expect(
      (
        await request('DELETE', '/v1/task-lists/list-1/tasks/task-1/tags', undefined, {
          tagId: tag.id,
          expectedVersion: '1'
        })
      ).statusCode
    ).toBe(200);
    expect(
      JSON.parse((await request('GET', '/v1/task-lists/list-1/tasks/task-1/tags')).body).data
    ).toEqual([]);
    const archived = JSON.parse(
      (
        await request('GET', '/v1/task-lists/list-1/tasks/task-1/tags', undefined, {
          view: 'archived'
        })
      ).body
    ).data;
    expect(archived).toEqual([{ ...tag, version: 2, archivedAt: expect.any(String) }]);
    expect(
      (await request('POST', '/v1/task-lists/list-1/tasks/task-1/tags', { tagId: tag.id }))
        .statusCode
    ).toBe(409);
    const restored = await request('POST', '/v1/task-lists/list-1/tasks/task-1/tags', {
      tagId: tag.id,
      expectedVersion: 2
    });
    expect(JSON.parse(restored.body).data).toEqual([{ ...tag, version: 3 }]);
    expect(JSON.parse((await request('GET', '/v1/tags')).body).data).toHaveLength(1);
  });

  it('confines Calendar job delegation to Loop reads and derived idempotent association', async () => {
    const fixture = new RestControllerFixture();
    const send = (method: string, path: string, body?: unknown): Promise<RestResponse> =>
      fixture.controller.handle(
        fixture.request({
          method,
          path,
          headers: { authorization: 'Bearer calendar-agent' },
          ...(body === undefined ? {} : { body: JSON.stringify(body) })
        })
      );
    await fixture.loopService.create('account-123', 'user-123', {
      title: 'Existing',
      outcome: 'Done'
    });
    for (const [method, path, body] of [
      ['GET', '/v1/task-lists', undefined],
      ['POST', '/v1/loops', { title: 'Forbidden', outcome: 'No' }],
      ['PATCH', '/v1/loops/loop-1', { title: 'Forbidden' }],
      ['POST', '/v1/loops/loop-1/close', { confirmed: true }],
      ['POST', '/v1/loops/loop-1/comments', { content: 'Forbidden' }]
    ] as const)
      expect((await send(method, path, body)).statusCode).toBe(403);
    expect((await send('GET', '/v1/loops')).statusCode).toBe(400);
    const bounded = await fixture.controller.handle(
      fixture.request({
        method: 'GET',
        path: '/v1/loops',
        headers: { authorization: 'Bearer calendar-agent' },
        query: { status: 'open', query: 'Existing', limit: '5' }
      })
    );
    expect(bounded.statusCode).toBe(200);
    expect(JSON.parse(bounded.body).data).toHaveLength(1);
    const excessive = await fixture.controller.handle(
      fixture.request({
        method: 'GET',
        path: '/v1/loops',
        headers: { authorization: 'Bearer calendar-agent' },
        query: { status: 'open', query: 'Existing', limit: '6' }
      })
    );
    expect(excessive.statusCode).toBe(400);
    expect(
      (await send('POST', '/v1/loops/loop-1/calendar-reference', { eventId: 'foreign' })).statusCode
    ).toBe(400);
    const applied = await send('POST', '/v1/loops/loop-1/calendar-reference', {
      expectedVersion: 1
    });
    expect(applied.statusCode).toBe(200);
    expect(JSON.parse(applied.body).data).toMatchObject({
      appended: true,
      replayed: false,
      referencePresent: true
    });
    const replay = await send('POST', '/v1/loops/loop-1/calendar-reference', {
      expectedVersion: 1
    });
    expect(JSON.parse(replay.body).data).toMatchObject({
      appended: false,
      replayed: true,
      referencePresent: true
    });
    const loop = JSON.parse((await send('GET', '/v1/loops/loop-1')).body).data;
    expect(loop.relatedRecords).toEqual([
      {
        kind: 'appointment',
        recordId: 'calendar:0e177595-84c1-43a9-a708-5a39d72763bd',
        label: 'Calendar event'
      }
    ]);
  });

  it('reads, updates, filters, and explicitly closes Loops without crossing tenants', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer life2-tenant' };
    const request = (
      method: string,
      path: string,
      body?: unknown,
      query: Record<string, string> = {}
    ): Promise<RestResponse> =>
      fixture.controller.handle(
        fixture.request({
          method: method as RestRequest['method'],
          path,
          headers,
          query,
          ...(body === undefined ? {} : { body: JSON.stringify(body) })
        })
      );

    expect(
      (
        await request('POST', '/v1/loops', {
          title: 'Follow up',
          description: 'Details',
          outcome: 'Done',
          dueDate: '2026-10-15',
          priority: 'high',
          relatedRecords: [{ kind: 'entity', recordId: 'entity-1', label: 'Person' }]
        })
      ).statusCode
    ).toBe(201);
    const own = await request('GET', '/v1/loops/loop-1');
    expect(JSON.parse(own.body).data).toMatchObject({
      id: 'loop-1',
      dueDate: '2026-10-15',
      version: 1
    });
    const foreign = await fixture.controller.handle(
      fixture.request({
        path: '/v1/loops/loop-1',
        headers: { authorization: 'Bearer life2-other' }
      })
    );
    expect(foreign.statusCode).toBe(404);
    expect((await request('PATCH', '/v1/loops/loop-1', { relatedRecords: [] })).statusCode).toBe(
      400
    );
    const changed = await request('PATCH', '/v1/loops/loop-1', {
      expectedVersion: JSON.parse(own.body).data.version,
      title: 'Updated',
      description: null,
      dueDate: null,
      priority: 'low',
      relatedRecords: []
    });
    expect(changed.statusCode).toBe(200);
    expect(
      (
        await request('PATCH', '/v1/loops/loop-1', {
          relatedRecords: [],
          expectedVersion: JSON.parse(own.body).data.version
        })
      ).statusCode
    ).toBe(409);
    expect(JSON.parse(changed.body).data).toMatchObject({
      version: 2,
      title: 'Updated',
      priority: 'low',
      relatedRecords: []
    });
    expect(
      JSON.parse((await request('GET', '/v1/loops', undefined, { status: 'closed' })).body).data
    ).toEqual([]);
    expect((await request('POST', '/v1/loops/loop-1/close', { confirmed: false })).statusCode).toBe(
      400
    );
    const closed = await request('POST', '/v1/loops/loop-1/close', { confirmed: true });
    expect(JSON.parse(closed.body).data.status).toBe('closed');
    expect(
      JSON.parse((await request('GET', '/v1/loops', undefined, { status: 'closed' })).body).data
    ).toHaveLength(1);
    expect((await request('PATCH', '/v1/loops/loop-1', { title: 'Too late' })).statusCode).toBe(
      409
    );
    expect((await request('GET', '/v1/loops/missing')).statusCode).toBe(404);
  });

  it('rejects malformed Loop bodies, unsupported fields, and automation reads', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer life2-tenant' };
    for (const [path, method, body] of [
      ['/v1/loops', 'POST', undefined],
      ['/v1/loops', 'POST', '{'],
      ['/v1/loops', 'POST', '[]'],
      ['/v1/loops', 'POST', '{"title":"T","outcome":"O","accountId":"tenant-b"}'],
      ['/v1/loops', 'POST', '{"title":12,"outcome":"O"}'],
      ['/v1/loops', 'POST', '{"title":"T","outcome":"O","relatedRecords":{}}'],
      [
        '/v1/loops',
        'POST',
        '{"title":"T","outcome":"O","relatedRecords":[{"kind":"task","recordId":"x","label":"X","url":"https://example.com"}]}'
      ],
      ['/v1/loops/missing', 'PATCH', '{}'],
      ['/v1/loops/missing', 'PATCH', '{"title":123}'],
      ['/v1/loops/missing/close', 'POST', '{"confirmed":false}']
    ] as const) {
      const response = await fixture.controller.handle(
        fixture.request({ path, method, headers, ...(body === undefined ? {} : { body }) })
      );
      expect(response.statusCode, `${method} ${path} ${body}`).toBe(400);
    }
    expect(
      (
        await fixture.controller.handle(
          fixture.request({ path: '/v1/loops', headers, query: { status: 'invalid' } })
        )
      ).statusCode
    ).toBe(400);
    for (const path of ['/v1/loops', '/v1/loops/loop-1']) {
      const response = await fixture.controller.handle(
        fixture.request({ path, headers: { authorization: 'Bearer rest-secret' } })
      );
      expect(response.statusCode).toBe(403);
    }
  });

  it('serves unauthenticated liveness without checking Todoist', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(fixture.request({}));

    expect(response.statusCode).toBe(200);
    expect(response.body).toContain('"status":"ok"');
  });

  it('checks the deployment-bound Todoist Shopping project for the public heartbeat', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({ path: '/health/heartbeat' })
    );

    expect(response.statusCode).toBe(200);
    expect(JSON.parse(response.body)).toEqual({
      status: 'healthy',
      component: 'lists-service'
    });
    expect(fixture.requestedTenantIds).toEqual(['account-123']);
  });

  it('reports an unavailable Todoist dependency as an unhealthy public heartbeat', async () => {
    const fixture = new RestControllerFixture();
    fixture.heartbeatHealthy = false;

    const response = await fixture.controller.handle(
      fixture.request({ path: '/health/heartbeat' })
    );

    expect(response.statusCode).toBe(503);
    expect(JSON.parse(response.body)).toEqual({
      status: 'unhealthy',
      component: 'lists-service'
    });
  });

  it('publishes the component semantic version and release revision without authentication', async () => {
    const previous = process.env['LIFE2_RELEASE_REVISION'];
    process.env['LIFE2_RELEASE_REVISION'] = 'lists-test-revision';
    try {
      const fixture = new RestControllerFixture();
      const response = await fixture.controller.handle(fixture.request({ path: '/version' }));
      expect(JSON.parse(response.body)).toEqual({
        schemaVersion: 1,
        component: 'lists-service',
        version: '0.16.0',
        revision: 'lists-test-revision'
      });
    } finally {
      if (previous === undefined) delete process.env['LIFE2_RELEASE_REVISION'];
      else process.env['LIFE2_RELEASE_REVISION'] = previous;
    }
  });

  it('protects every endpoint except liveness', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({ path: '/v1/items', method: 'GET' })
    );

    expect(response.statusCode).toBe(401);
    expect(response.body).not.toContain('rest-secret');
  });

  it('lists active items in the standard envelope', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({
        path: '/v1/items',
        method: 'GET',
        headers: { authorization: 'Bearer rest-secret' }
      })
    );

    expect(response.statusCode).toBe(200);
    expect(JSON.parse(response.body)).toEqual({
      data: [expect.objectContaining({ id: '1', content: 'milk', isCompleted: false })],
      meta: { requestId: 'request-1', count: 1 }
    });
  });

  it('returns the current active list as a downloadable PDF', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({
        path: '/v1/items.pdf',
        method: 'GET',
        headers: { authorization: 'Bearer rest-secret' }
      })
    );

    const pdf = Buffer.from(response.body, 'base64');
    expect(response.statusCode).toBe(200);
    expect(response.headers['content-type']).toBe('application/pdf');
    expect(response.headers['content-disposition']).toBe(
      'attachment; filename="shopping-list.pdf"'
    );
    expect(response.isBase64Encoded).toBe(true);
    expect(pdf.subarray(0, 5).toString('ascii')).toBe('%PDF-');
    expect(pdf.subarray(-6).toString('ascii')).toContain('%%EOF');
  }, 30_000);

  it('returns 201 for a new item and 200 for an exact duplicate', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer rest-secret' };

    const created = await fixture.controller.handle(
      fixture.request({
        path: '/v1/items',
        method: 'POST',
        headers,
        body: JSON.stringify({ content: 'tea' })
      })
    );
    const duplicate = await fixture.controller.handle(
      fixture.request({
        path: '/v1/items',
        method: 'POST',
        headers,
        body: JSON.stringify({ content: ' TEA ' })
      })
    );

    expect(created.statusCode).toBe(201);
    expect(duplicate.statusCode).toBe(200);
    expect(JSON.parse(duplicate.body).meta.alreadyExists).toBe(true);
  });

  it('rejects unknown add-item fields', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({
        path: '/v1/items',
        method: 'POST',
        headers: { authorization: 'Bearer rest-secret' },
        body: JSON.stringify({ content: 'tea', projectId: 'attacker-choice' })
      })
    );

    expect(response.statusCode).toBe(400);
  });

  it('requires the destructive confirmation header when clearing completed items', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({
        path: '/v1/items',
        method: 'DELETE',
        headers: { authorization: 'Bearer rest-secret' },
        query: { status: 'completed' }
      })
    );

    expect(response.statusCode).toBe(400);
    expect(fixture.repository.deletedIds).toEqual([]);
  });

  it('maps complete, reopen, and delete routes to the shared service', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer rest-secret' };

    await fixture.controller.handle(
      fixture.request({ path: '/v1/items/1/complete', method: 'POST', headers })
    );
    await fixture.controller.handle(
      fixture.request({ path: '/v1/items/1/reopen', method: 'POST', headers })
    );
    const resolved = fixture.requestedTenantIds.length;
    for (const [path, query] of [
      ['/v1/items/1', {}],
      ['/v1/items', { status: 'completed' }]
    ] as const) {
      const held = await fixture.controller.handle(
        fixture.request({
          path,
          method: 'DELETE',
          query,
          headers: { ...headers, 'x-confirm-destructive-action': 'true' }
        })
      );
      expect(held.statusCode).toBe(409);
      expect(JSON.parse(held.body).error.code).toBe('PROVIDER_RETENTION_REQUIRED');
    }
    expect(fixture.requestedTenantIds).toHaveLength(resolved);
    expect(fixture.repository.completedIds).toEqual(['1']);
    expect(fixture.repository.reopenedIds).toEqual(['1']);
    expect(fixture.repository.deletedIds).toEqual([]);
  });

  it('updates an active shopping item through the verified tenant service', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({
        path: '/v1/items/1',
        method: 'PATCH',
        headers: { authorization: 'Bearer life2-tenant' },
        body: JSON.stringify({ content: 'oat milk' })
      })
    );

    expect(response.statusCode).toBe(200);
    expect(JSON.parse(response.body)).toEqual({
      data: expect.objectContaining({ id: '1', content: 'oat milk', isCompleted: false }),
      meta: { requestId: 'request-1' }
    });
    expect(fixture.requestedTenantIds).toEqual(['account-123']);
  });

  it('reads sections using the authenticated tenant and rejects automation or anonymous access', async () => {
    const fixture = new RestControllerFixture();
    const path = '/v1/task-lists/list-1/sections';
    for (const token of ['rest-secret', '']) {
      const denied = await fixture.controller.handle(
        fixture.request({ path, headers: { authorization: `Bearer ${token}` } })
      );
      expect(denied.statusCode).toBe(token ? 403 : 401);
    }
    expect(fixture.requestedTenantIds).toEqual([]);
    const response = await fixture.controller.handle(
      fixture.request({ path, headers: { authorization: 'Bearer life2-tenant' } })
    );
    expect(response.statusCode).toBe(200);
    expect(JSON.parse(response.body).data).toEqual([
      { id: 'waiting', listId: 'list-1', name: 'Waiting' }
    ]);
    expect(fixture.requestedTenantIds).toEqual(['account-123']);
  });

  it('passes section filtering to the authenticated tenant service', async () => {
    const fixture = new RestControllerFixture();
    const path = '/v1/task-lists/list-1/tasks';
    const calls: unknown[] = [];
    fixture.taskListService.listTasks = async (...args): Promise<[]> => {
      calls.push(args);
      return [];
    };
    const response = await fixture.controller.handle(
      fixture.request({
        path,
        query: { sectionId: 'waiting' },
        headers: { authorization: 'Bearer life2-tenant' }
      })
    );
    expect(response.statusCode).toBe(200);
    expect(calls).toEqual([['list-1', 'active', 'waiting']]);
  });

  it('creates and lists named task lists', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer life2-tenant' };

    const created = await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists',
        method: 'POST',
        headers,
        body: JSON.stringify({ name: 'Errands' })
      })
    );
    const listed = await fixture.controller.handle(
      fixture.request({ path: '/v1/task-lists', method: 'GET', headers })
    );

    expect(created.statusCode).toBe(201);
    expect(JSON.parse(created.body).data).toMatchObject({ name: 'Errands' });
    expect(JSON.parse(listed.body).meta.count).toBe(2);
    expect(fixture.requestedTenantIds).toEqual(['account-123', 'account-123']);
  });

  it('searches only the Life2 tenant task-list service with a bounded body', async () => {
    const fixture = new RestControllerFixture();
    const response = await fixture.controller.handle(
      fixture.request({
        path: '/api/v1/search',
        method: 'POST',
        headers: { authorization: 'Bearer life2-tenant' },
        body: JSON.stringify({ query: 'milk', limit: 5, accountId: 'account-456' })
      })
    );

    expect(response.statusCode).toBe(200);
    expect(response.headers['cache-control']).toBe('private, no-store');
    expect(JSON.parse(response.body)).toEqual({
      items: [
        {
          kind: 'task-list-task',
          resourceId: 'task-1',
          title: 'Milk',
          summary: 'Home',
          matchedField: 'content',
          score: 1,
          target: { routeName: 'task-lists', params: { listId: 'list-1', taskId: 'task-1' } }
        }
      ]
    });
    expect(fixture.requestedTenantIds).toEqual(['account-123']);
  });

  it('rejects automation credentials and unbounded workspace search input', async () => {
    const fixture = new RestControllerFixture();
    const request = (authorization: string, body: object): Promise<RestResponse> =>
      fixture.controller.handle(
        fixture.request({
          path: '/api/v1/search',
          method: 'POST',
          headers: { authorization },
          body: JSON.stringify(body)
        })
      );

    expect((await request('Bearer rest-secret', { query: 'milk', limit: 5 })).statusCode).toBe(403);
    expect((await request('Bearer life2-tenant', { query: 'x', limit: 5 })).statusCode).toBe(400);
    expect((await request('Bearer life2-tenant', { query: 'milk', limit: 31 })).statusCode).toBe(
      400
    );
  });

  it('requires a tenant-identifying Life2 JWT for Task Lists and exposes tenant connection state', async () => {
    const fixture = new RestControllerFixture();

    const automation = await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists',
        headers: { authorization: 'Bearer rest-secret' }
      })
    );
    const connected = await fixture.controller.handle(
      fixture.request({
        path: '/v1/todoist/connection',
        headers: { authorization: 'Bearer life2-tenant' }
      })
    );
    const otherTenant = await fixture.controller.handle(
      fixture.request({
        path: '/v1/todoist/connection',
        headers: { authorization: 'Bearer life2-other' }
      })
    );

    expect(automation.statusCode).toBe(403);
    expect(JSON.parse(connected.body).data).toEqual({
      status: 'connected',
      canManageConnection: false
    });
    expect(JSON.parse(otherTenant.body).data).toEqual({
      status: 'connected',
      canManageConnection: false
    });
  });

  it('resolves Shopping from each verified tenant connection', async () => {
    const fixture = new RestControllerFixture();
    const response = await fixture.controller.handle(
      fixture.request({
        path: '/v1/items',
        headers: { authorization: 'Bearer life2-other' }
      })
    );
    expect(response.statusCode).toBe(200);
    expect(response.body).toContain('tenant-b-item');
    expect(response.body).not.toContain('milk');
    expect(fixture.requestedTenantIds).toEqual(['account-456']);
  });

  it('limits email delegations to fixed dispatch routes and requires their task scope', async () => {
    const fixture = new RestControllerFixture();
    for (const [method, path] of [
      ['GET', '/v1/items'],
      ['DELETE', '/v1/task-lists/list-1'],
      ['PATCH', '/v1/task-lists/list-1/tasks/task-1'],
      ['GET', '/v1/tags'],
      ['POST', '/v1/task-lists']
    ] as const) {
      const response = await fixture.controller.handle(
        fixture.request({
          method,
          path,
          headers: { authorization: 'Bearer email-agent' },
          body: JSON.stringify({ content: 'Forbidden', name: 'Forbidden' })
        })
      );
      expect(response.statusCode).toBe(403);
    }
    const missingScope = await fixture.controller.handle(
      fixture.request({
        method: 'GET',
        path: '/v1/task-lists',
        headers: { authorization: 'Bearer email-agent-no-scope' }
      })
    );
    expect(missingScope.statusCode).toBe(403);
    for (const path of ['/v1/task-lists', '/v1/task-lists/list-1/tasks']) {
      const allowed = await fixture.controller.handle(
        fixture.request({ method: 'GET', path, headers: { authorization: 'Bearer email-agent' } })
      );
      expect(allowed.statusCode).toBe(200);
    }
  });

  it('supports tenant-authenticated feedback comments and rejects invalid dispatch keys', async () => {
    const fixture = new RestControllerFixture();
    const headers = {
      authorization: 'Bearer life2-tenant',
      'idempotency-key': '123e4567-e89b-42d3-a456-426614174000'
    };
    const response = await fixture.controller.handle(
      fixture.request({
        method: 'POST',
        path: '/v1/task-lists/list-1/tasks/task-1/comments',
        headers,
        body: JSON.stringify({ content: 'Feedback' })
      })
    );
    expect(response.statusCode).toBe(201);
    expect(JSON.parse(response.body).data).toEqual({
      id: 'comment-1',
      taskId: 'task-1',
      content: 'Feedback'
    });
    for (const path of [
      '/v1/task-lists/list-1/tasks',
      '/v1/task-lists/list-1/tasks/task-1/comments'
    ]) {
      const invalid = await fixture.controller.handle(
        fixture.request({
          method: 'POST',
          path,
          headers: { ...headers, 'idempotency-key': 'bad-key' },
          body: JSON.stringify({ content: 'Feedback' })
        })
      );
      expect(invalid.statusCode).toBe(400);
    }
    const automation = await fixture.controller.handle(
      fixture.request({
        method: 'POST',
        path: '/v1/task-lists/list-1/tasks/task-1/comments',
        headers: { authorization: 'Bearer rest-secret' },
        body: JSON.stringify({ content: 'Feedback' })
      })
    );
    expect(automation.statusCode).toBe(403);
  });

  it('supports nested task create, edit, complete, delete, and list routes', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer life2-tenant' };

    const created = await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists/list-1/tasks',
        method: 'POST',
        headers,
        body: JSON.stringify({ content: 'Tea' })
      })
    );
    const updated = await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists/list-1/tasks/task-1',
        method: 'PATCH',
        headers,
        body: JSON.stringify({ content: 'Oat milk' })
      })
    );
    await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists/list-1/tasks/task-1/complete',
        method: 'POST',
        headers
      })
    );
    const held = await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists/list-1/tasks/task-2',
        method: 'DELETE',
        headers
      })
    );
    const listed = await fixture.controller.handle(
      fixture.request({ path: '/v1/task-lists/list-1/tasks', method: 'GET', headers })
    );

    expect(created.statusCode).toBe(201);
    expect(JSON.parse(updated.body).data).toMatchObject({ content: 'Oat milk', position: 1 });
    expect(fixture.taskListRepository.completedIds).toContain('task-1');
    expect(held.statusCode).toBe(400);
    expect(JSON.parse(held.body).error.code).toBe('DESTRUCTIVE_ACTION_NOT_CONFIRMED');
    expect(fixture.taskListRepository.deletedIds).toEqual([]);
    expect(JSON.parse(listed.body).meta.count).toBe(3);
  });

  it('reorders only with a strict taskIds body', async () => {
    const fixture = new RestControllerFixture();
    const response = await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists/list-1/tasks/order',
        method: 'PUT',
        headers: { authorization: 'Bearer life2-tenant' },
        body: JSON.stringify({ taskIds: ['task-2', 'task-1'] })
      })
    );

    expect(response.statusCode).toBe(200);
    expect(fixture.taskListRepository.reordered).toEqual([
      { id: 'task-2', position: 1 },
      { id: 'task-1', position: 2 }
    ]);
  });

  it('refuses to archive a project with open tasks', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer life2-tenant' };

    const rejected = await fixture.controller.handle(
      fixture.request({ path: '/v1/task-lists/list-1', method: 'DELETE', headers })
    );
    const deleted = await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists/list-1',
        method: 'DELETE',
        headers: { ...headers, 'x-confirm-destructive-action': 'true' }
      })
    );

    expect(rejected.statusCode).toBe(400);
    expect(deleted.statusCode).toBe(409);
    expect(JSON.parse(deleted.body).error.code).toBe('TODOIST_PROJECT_HAS_OPEN_TASKS');
    expect(fixture.taskListRepository.completedIds).toEqual([]);
    expect(fixture.requestedTenantIds).toEqual(['account-123']);
    expect(fixture.taskListRepository.archivedIds).toEqual([]);
  });

  it('requires literal deletion intent and cascade acknowledgement before deleting a task', async () => {
    const fixture = new RestControllerFixture();
    const headers = { authorization: 'Bearer life2-tenant' };
    const deleteTask = async (confirmation: object): Promise<RestResponse> =>
      fixture.controller.handle(
        fixture.request({
          path: '/v1/task-lists/list-1/tasks/task-1',
          method: 'DELETE',
          headers,
          body: JSON.stringify(confirmation)
        })
      );

    for (const body of [
      { confirmed: true },
      { acknowledgeCascade: true },
      { confirmed: true, acknowledgeCascade: 'true' },
      { confirmed: false, acknowledgeCascade: true }
    ]) {
      const denied = await deleteTask(body);
      expect(denied.statusCode).toBe(400);
      expect(JSON.parse(denied.body).error.message).toContain('subtasks');
    }
    expect(fixture.requestedTenantIds).toEqual([]);
    const deleted = await deleteTask({ confirmed: true, acknowledgeCascade: true });
    expect(deleted.statusCode).toBe(200);
    expect(JSON.parse(deleted.body).data).toEqual({ deleted: true });
    expect(fixture.taskListRepository.deletedIds).toEqual(['task-1']);
    expect(fixture.taskListRepository.completedIds).toEqual([]);
  });

  it('returns a conflict for a confirmed archive request on an empty project', async () => {
    const fixture = new RestControllerFixture();
    fixture.taskListRepository.tasks.length = 0;
    const response = await fixture.controller.handle(
      fixture.request({
        path: '/v1/task-lists/list-1',
        method: 'DELETE',
        headers: { authorization: 'Bearer life2-tenant' },
        body: JSON.stringify({ confirmed: true })
      })
    );
    expect(response.statusCode).toBe(409);
    expect(JSON.parse(response.body).error.code).toBe(
      'TODOIST_PROJECT_ARCHIVE_CONCURRENCY_UNVERIFIABLE'
    );
    expect(fixture.taskListRepository.archivedIds).toEqual([]);
    expect(fixture.taskListRepository.completedIds).toEqual([]);
    expect(fixture.taskListRepository.deletedIds).toEqual([]);
  });

  it('serves authenticated readiness', async () => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({
        path: '/health/ready',
        headers: { authorization: 'Bearer rest-secret' }
      })
    );

    expect(response.statusCode).toBe(200);
    expect(response.body).toContain('"ready"');
  });

  it.each([
    { path: '/v1/items', method: 'GET', query: { status: 'invalid' } },
    { path: '/v1/items', method: 'POST', body: '{not-json' },
    { path: '/v1/unknown', method: 'GET' }
  ])('returns a safe client error for malformed or unknown requests', async (input) => {
    const fixture = new RestControllerFixture();

    const response = await fixture.controller.handle(
      fixture.request({
        ...input,
        headers: { authorization: 'Bearer rest-secret' }
      })
    );

    expect(response.statusCode).toBeGreaterThanOrEqual(400);
    expect(response.body).not.toContain('stack');
  });
});
