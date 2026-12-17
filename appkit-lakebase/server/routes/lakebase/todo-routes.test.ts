import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import type { Application, Request, Response } from 'express';

// Identity: the AppKit helper returns whatever the test set for the current request.
const identity = vi.hoisted(() => ({ actor: undefined as string | undefined }));
vi.mock('@databricks/appkit', () => ({
  getCurrentActorId: () => identity.actor,
}));

import {
  ADD_OWNER_COLUMN_SQL,
  CREATE_OWNER_INDEX_SQL,
  CREATE_TABLE_SQL,
  DELETE_TODO_SQL,
  INSERT_TODO_SQL,
  LIST_TODOS_SQL,
  SETUP_SCHEMA_SQL,
  TABLE_EXISTS_SQL,
  TOGGLE_TODO_SQL,
  setupSampleLakebaseRoutes,
} from './todo-routes';

type Row = { id: number; title: string; completed: boolean; created_at: string; owner: string | null };

/**
 * In-memory stand-in for the app.todos table. It handles the exact statements the routes
 * send and applies their owner predicate to the parameters in the order the routes pass
 * them. It does not run SQL; the deploy validation is the real Postgres check.
 */
class FakeTodosDb {
  rows: Row[] = [];
  nextId = 1;
  calls: string[] = [];
  tableExists = true;
  queries = 0;

  query = (text: string, params: unknown[] = []): Promise<{ rows: Record<string, unknown>[] }> =>
    Promise.resolve(this.run(text, params));

  private run(text: string, params: unknown[]): { rows: Record<string, unknown>[] } {
    this.queries += 1;
    this.calls.push(text);
    const pick = (r: Row) => ({ id: r.id, title: r.title, completed: r.completed, created_at: r.created_at });
    switch (text) {
      case TABLE_EXISTS_SQL:
        return { rows: this.tableExists ? [{ '?column?': 1 }] : [] };
      case LIST_TODOS_SQL:
        return { rows: this.rows.filter((r) => r.owner === params[0]).map(pick) };
      case INSERT_TODO_SQL: {
        const row: Row = {
          id: this.nextId++,
          title: params[0] as string,
          completed: false,
          created_at: new Date(0).toISOString(),
          owner: params[1] as string,
        };
        this.rows.push(row);
        return { rows: [pick(row)] };
      }
      case TOGGLE_TODO_SQL: {
        // SQL `owner = $2` never matches NULL, so legacy rows are excluded here too.
        const row = this.rows.find((r) => r.id === params[0] && r.owner !== null && r.owner === params[1]);
        if (!row) return { rows: [] };
        row.completed = !row.completed;
        return { rows: [pick(row)] };
      }
      case DELETE_TODO_SQL: {
        const idx = this.rows.findIndex((r) => r.id === params[0] && r.owner !== null && r.owner === params[1]);
        if (idx < 0) return { rows: [] };
        const [gone] = this.rows.splice(idx, 1);
        return { rows: [{ id: gone.id }] };
      }
      case SETUP_SCHEMA_SQL:
      case CREATE_TABLE_SQL:
      case ADD_OWNER_COLUMN_SQL:
      case CREATE_OWNER_INDEX_SQL:
        return { rows: [] };
      default:
        throw new Error(`unexpected SQL: ${text}`);
    }
  }
}

type Handler = (req: Request, res: Response) => Promise<void>;

/** Requests carry a user ID or nothing, and a token flag (AppKit refuses a scope with no token). */
interface FakeReq {
  userId?: string;
  token?: boolean;
  params?: Record<string, string>;
  body?: unknown;
}

function makeApp(routes: Map<string, Handler>): Application {
  const register = (method: string) => (path: string, handler: Handler) => {
    routes.set(`${method} ${path}`, handler);
  };
  return { get: register('GET'), post: register('POST'), patch: register('PATCH'), delete: register('DELETE') } as unknown as Application;
}

/** Fake AppKit: asUser(req) opens a scope only when the request carries a token. */
function makeAppKit(db: FakeTodosDb) {
  const routes = new Map<string, Handler>();
  const appkit = {
    lakebase: { query: db.query },
    server: {
      extend: (fn: (app: Application) => void) => fn(makeApp(routes)),
    },
    asUser: (req: Request) => ({
      run: async <T>(fn: () => T | Promise<T>): Promise<T> => {
        const r = req as unknown as FakeReq;
        // Mirrors AppKit's createRequestScope: no token and no proxy user header in
        // development is a fallback with no caller; any other missing token throws.
        const devFallback = !r.token && !r.userId && process.env.NODE_ENV === 'development';
        if (!r.token && !devFallback) {
          throw new Error('missing user token');
        }
        identity.actor = r.token ? r.userId : undefined;
        try {
          return await fn();
        } finally {
          identity.actor = undefined;
        }
      },
    }),
  };
  return { appkit, routes };
}

function call(routes: Map<string, Handler>, method: string, path: string, req: FakeReq) {
  const handler = routes.get(`${method} ${path}`);
  if (!handler) throw new Error(`no route ${method} ${path}`);
  const res = {
    statusCode: 200,
    body: undefined as unknown,
    status(code: number) {
      this.statusCode = code;
      return this;
    },
    json(payload: unknown) {
      this.body = payload;
      return this;
    },
    send(payload?: unknown) {
      this.body = payload;
      return this;
    },
  };
  return handler(req as unknown as Request, res as unknown as Response).then(() => res);
}

const SIGNED_IN = (userId: string): FakeReq => ({ userId, token: true });

async function setup(db: FakeTodosDb) {
  const { appkit, routes } = makeAppKit(db);
  await setupSampleLakebaseRoutes(appkit);
  return routes;
}

describe('todo routes: per-user scoping', () => {
  let db: FakeTodosDb;
  let routes: Map<string, Handler>;
  let savedEnv: string | undefined;

  beforeEach(async () => {
    savedEnv = process.env.NODE_ENV;
    process.env.NODE_ENV = 'production';
    db = new FakeTodosDb();
    routes = await setup(db);
  });

  afterEach(() => {
    if (savedEnv === undefined) delete process.env.NODE_ENV;
    else process.env.NODE_ENV = savedEnv;
    identity.actor = undefined;
  });

  test('a user lists only their own todos', async () => {
    await call(routes, 'POST', '/api/lakebase/todos', { ...SIGNED_IN('user-a'), body: { title: 'A todo' } });
    await call(routes, 'POST', '/api/lakebase/todos', { ...SIGNED_IN('user-b'), body: { title: 'B todo' } });

    const a = await call(routes, 'GET', '/api/lakebase/todos', SIGNED_IN('user-a'));
    expect((a.body as { title: string }[]).map((t) => t.title)).toEqual(['A todo']);
    const b = await call(routes, 'GET', '/api/lakebase/todos', SIGNED_IN('user-b'));
    expect((b.body as { title: string }[]).map((t) => t.title)).toEqual(['B todo']);
  });

  test('creation stamps the signed-in user as owner', async () => {
    const res = await call(routes, 'POST', '/api/lakebase/todos', { ...SIGNED_IN('user-a'), body: { title: 'mine' } });
    expect(res.statusCode).toBe(201);
    const id = (res.body as { id: number }).id;
    expect(db.rows.find((r) => r.id === id)?.owner).toBe('user-a');
  });

  test("user A cannot toggle user B's todo: 404 and B's todo is unchanged", async () => {
    const created = await call(routes, 'POST', '/api/lakebase/todos', { ...SIGNED_IN('user-b'), body: { title: 'B todo' } });
    const id = (created.body as { id: number }).id;

    const res = await call(routes, 'PATCH', '/api/lakebase/todos/:id', {
      ...SIGNED_IN('user-a'),
      params: { id: String(id) },
    });
    expect(res.statusCode).toBe(404);
    expect(db.rows.find((r) => r.id === id)?.completed).toBe(false);
  });

  test("user A cannot delete user B's todo: 404 and B's todo still exists", async () => {
    const created = await call(routes, 'POST', '/api/lakebase/todos', { ...SIGNED_IN('user-b'), body: { title: 'B todo' } });
    const id = (created.body as { id: number }).id;

    const res = await call(routes, 'DELETE', '/api/lakebase/todos/:id', {
      ...SIGNED_IN('user-a'),
      params: { id: String(id) },
    });
    expect(res.statusCode).toBe(404);
    expect(db.rows.some((r) => r.id === id)).toBe(true);
  });

  test('the owner can toggle and delete their own todo', async () => {
    const created = await call(routes, 'POST', '/api/lakebase/todos', { ...SIGNED_IN('user-a'), body: { title: 'mine' } });
    const id = (created.body as { id: number }).id;

    const toggled = await call(routes, 'PATCH', '/api/lakebase/todos/:id', { ...SIGNED_IN('user-a'), params: { id: String(id) } });
    expect(toggled.statusCode).toBe(200);
    expect((toggled.body as { completed: boolean }).completed).toBe(true);

    const deleted = await call(routes, 'DELETE', '/api/lakebase/todos/:id', { ...SIGNED_IN('user-a'), params: { id: String(id) } });
    expect(deleted.statusCode).toBe(204);
    expect(db.rows.some((r) => r.id === id)).toBe(false);
  });

  test('a missing id returns 404 for the owner too', async () => {
    const res = await call(routes, 'DELETE', '/api/lakebase/todos/:id', { ...SIGNED_IN('user-a'), params: { id: '999' } });
    expect(res.statusCode).toBe(404);
  });

  test('legacy rows with a NULL owner are hidden from every user and cannot be changed', async () => {
    db.rows.push({ id: 50, title: 'legacy shared todo', completed: false, created_at: new Date(0).toISOString(), owner: null });

    const a = await call(routes, 'GET', '/api/lakebase/todos', SIGNED_IN('user-a'));
    expect(a.body).toEqual([]);

    const toggled = await call(routes, 'PATCH', '/api/lakebase/todos/:id', { ...SIGNED_IN('user-a'), params: { id: '50' } });
    expect(toggled.statusCode).toBe(404);
    const deleted = await call(routes, 'DELETE', '/api/lakebase/todos/:id', { ...SIGNED_IN('user-a'), params: { id: '50' } });
    expect(deleted.statusCode).toBe(404);

    expect(db.rows.find((r) => r.id === 50)).toMatchObject({ title: 'legacy shared todo', completed: false, owner: null });
  });

  test('without an identity in production every route refuses and runs no SQL', async () => {
    const before = db.queries;
    const noToken = { userId: 'user-a', token: false };
    const list = await call(routes, 'GET', '/api/lakebase/todos', noToken);
    const create = await call(routes, 'POST', '/api/lakebase/todos', { ...noToken, body: { title: 'x' } });
    const toggle = await call(routes, 'PATCH', '/api/lakebase/todos/:id', { ...noToken, params: { id: '1' } });
    const remove = await call(routes, 'DELETE', '/api/lakebase/todos/:id', { ...noToken, params: { id: '1' } });
    expect([list.statusCode, create.statusCode, toggle.statusCode, remove.statusCode]).toEqual([401, 401, 401, 401]);
    expect(db.queries).toBe(before);
  });

  test('local development without a proxy uses the dev-user owner', async () => {
    process.env.NODE_ENV = 'development';
    const created = await call(routes, 'POST', '/api/lakebase/todos', { token: false, body: { title: 'local' } });
    expect(created.statusCode).toBe(201);
    expect(db.rows.find((r) => r.title === 'local')?.owner).toBe('dev-user');
  });
});

describe('todo routes: schema setup', () => {
  test('a fresh database creates the table with an owner column and index', async () => {
    const db = new FakeTodosDb();
    db.tableExists = false;
    await setupSampleLakebaseRoutes(makeAppKit(db).appkit);
    expect(db.calls).toEqual([TABLE_EXISTS_SQL, SETUP_SCHEMA_SQL, CREATE_TABLE_SQL, ADD_OWNER_COLUMN_SQL, CREATE_OWNER_INDEX_SQL]);
    expect(CREATE_TABLE_SQL).toContain('owner TEXT');
  });

  test('an existing table (no owner column yet) is migrated on start, not recreated', async () => {
    const db = new FakeTodosDb();
    db.tableExists = true;
    await setupSampleLakebaseRoutes(makeAppKit(db).appkit);
    expect(db.calls).toEqual([TABLE_EXISTS_SQL, ADD_OWNER_COLUMN_SQL, CREATE_OWNER_INDEX_SQL]);
    expect(ADD_OWNER_COLUMN_SQL).toContain('ADD COLUMN IF NOT EXISTS owner');
    expect(CREATE_OWNER_INDEX_SQL).toContain('IF NOT EXISTS');
  });
});
