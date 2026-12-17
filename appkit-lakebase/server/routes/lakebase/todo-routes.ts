// Todos are scoped to the signed-in user at the APP level. Every query runs over the
// app's own Lakebase (service principal) connection and filters on an `owner` column.
// This is NOT Postgres-enforced on-behalf-of-user access: AppKit 0.107.4 treats
// `postgres` as app-only in appkit.asUser(req), so the connection cannot be the user's.
// It will move to real OBO once AppKit supports Lakebase in that API.
// See README "Per-user todos".

import { z } from 'zod';
import type { Application, Request } from 'express';
import { getCurrentActorId } from '@databricks/appkit';

interface AppKitWithLakebase {
  lakebase: {
    query(text: string, params?: unknown[]): Promise<{ rows: Record<string, unknown>[] }>;
  };
  server: {
    extend(fn: (app: Application) => void): void;
  };
  asUser(req: Request): { run<T>(fn: () => T | Promise<T>): Promise<T> };
}

export const TABLE_EXISTS_SQL = `
  SELECT 1 FROM information_schema.tables
  WHERE table_schema = 'app' AND table_name = 'todos'
`;

export const SETUP_SCHEMA_SQL = `CREATE SCHEMA IF NOT EXISTS app`;

export const CREATE_TABLE_SQL = `
  CREATE TABLE IF NOT EXISTS app.todos (
    id SERIAL PRIMARY KEY,
    title TEXT NOT NULL,
    completed BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    owner TEXT
  )
`;

// Tables created before per-user scoping have no owner column. These run on every start.
// Existing rows keep a NULL owner, which no signed-in user matches (see README).
export const ADD_OWNER_COLUMN_SQL = `ALTER TABLE app.todos ADD COLUMN IF NOT EXISTS owner TEXT`;
export const CREATE_OWNER_INDEX_SQL = `CREATE INDEX IF NOT EXISTS todos_owner_idx ON app.todos (owner)`;

export const LIST_TODOS_SQL =
  'SELECT id, title, completed, created_at FROM app.todos WHERE owner = $1 ORDER BY created_at DESC';
export const INSERT_TODO_SQL =
  'INSERT INTO app.todos (title, owner) VALUES ($1, $2) RETURNING id, title, completed, created_at';
export const TOGGLE_TODO_SQL =
  'UPDATE app.todos SET completed = NOT completed WHERE id = $1 AND owner = $2 RETURNING id, title, completed, created_at';
export const DELETE_TODO_SQL = 'DELETE FROM app.todos WHERE id = $1 AND owner = $2 RETURNING id';

const CreateTodoBody = z.object({ title: z.string().trim().min(1).max(500) });

function parseTodoId(raw: string): number | null {
  if (!/^\d+$/.test(raw)) return null;
  const id = Number(raw);
  return id > 0 && Number.isSafeInteger(id) ? id : null;
}

/**
 * The signed-in user's ID, from AppKit's own caller scope (the x-forwarded-user header
 * the Apps proxy sets, checked by AppKit against the forwarded token). Returns null when
 * there is no identity, so the request is refused (fail closed). Local development
 * without the proxy uses the fixed owner `dev-user`, which is what AppKit uses there.
 */
export async function ownerFor(appkit: AppKitWithLakebase, req: Request): Promise<string | null> {
  try {
    const id = await appkit.asUser(req).run(() => getCurrentActorId());
    if (id) return id;
  } catch {
    // AppKit refuses the scope when the proxy forwarded a user but no token, or when
    // the token is missing outside development. Treat both as no identity.
    return null;
  }
  return process.env.NODE_ENV === 'development' ? 'dev-user' : null;
}

export async function setupSampleLakebaseRoutes(appkit: AppKitWithLakebase) {
  try {
    const { rows } = await appkit.lakebase.query(TABLE_EXISTS_SQL);
    if (rows.length > 0) {
      console.log('[lakebase] Table app.todos already exists, skipping create');
    } else {
      await appkit.lakebase.query(SETUP_SCHEMA_SQL);
      await appkit.lakebase.query(CREATE_TABLE_SQL);
      console.log('[lakebase] Created schema and table app.todos');
    }
    await appkit.lakebase.query(ADD_OWNER_COLUMN_SQL);
    await appkit.lakebase.query(CREATE_OWNER_INDEX_SQL);
  } catch (err) {
    console.warn('[lakebase] Database setup failed:', (err as Error).message);
    console.warn('[lakebase] Routes will be registered but may return errors');
    console.warn('[lakebase] See https://developers.databricks.com/docs/appkit/v0/plugins/lakebase#database-permissions for troubleshooting');
  }

  appkit.server.extend((app) => {
    app.get('/api/lakebase/todos', async (req, res) => {
      const owner = await ownerFor(appkit, req);
      if (!owner) {
        res.status(401).json({ error: 'Sign in required' });
        return;
      }
      try {
        const result = await appkit.lakebase.query(LIST_TODOS_SQL, [owner]);
        res.json(result.rows);
      } catch (err) {
        console.error('Failed to list todos:', err);
        res.status(500).json({ error: 'Failed to list todos' });
      }
    });

    app.post('/api/lakebase/todos', async (req, res) => {
      const owner = await ownerFor(appkit, req);
      if (!owner) {
        res.status(401).json({ error: 'Sign in required' });
        return;
      }
      try {
        const parsed = CreateTodoBody.safeParse(req.body);
        if (!parsed.success) {
          res.status(400).json({ error: 'title is required (max 500 characters)' });
          return;
        }
        const result = await appkit.lakebase.query(INSERT_TODO_SQL, [parsed.data.title, owner]);
        res.status(201).json(result.rows[0]);
      } catch (err) {
        console.error('Failed to create todo:', err);
        res.status(500).json({ error: 'Failed to create todo' });
      }
    });

    app.patch('/api/lakebase/todos/:id', async (req, res) => {
      const owner = await ownerFor(appkit, req);
      if (!owner) {
        res.status(401).json({ error: 'Sign in required' });
        return;
      }
      try {
        const id = parseTodoId(req.params.id);
        if (id === null) {
          res.status(400).json({ error: 'Invalid id' });
          return;
        }
        // Another user's todo, a legacy NULL-owner row, and a missing id all match nothing.
        const result = await appkit.lakebase.query(TOGGLE_TODO_SQL, [id, owner]);
        if (result.rows.length === 0) {
          res.status(404).json({ error: 'Todo not found' });
          return;
        }
        res.json(result.rows[0]);
      } catch (err) {
        console.error('Failed to update todo:', err);
        res.status(500).json({ error: 'Failed to update todo' });
      }
    });

    app.delete('/api/lakebase/todos/:id', async (req, res) => {
      const owner = await ownerFor(appkit, req);
      if (!owner) {
        res.status(401).json({ error: 'Sign in required' });
        return;
      }
      try {
        const id = parseTodoId(req.params.id);
        if (id === null) {
          res.status(400).json({ error: 'Invalid id' });
          return;
        }
        const result = await appkit.lakebase.query(DELETE_TODO_SQL, [id, owner]);
        if (result.rows.length === 0) {
          res.status(404).json({ error: 'Todo not found' });
          return;
        }
        res.status(204).send();
      } catch (err) {
        console.error('Failed to delete todo:', err);
        res.status(500).json({ error: 'Failed to delete todo' });
      }
    });
  });
}
