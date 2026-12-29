import { z } from 'zod';
import type { Application, Request } from 'express';
import { sql } from '@databricks/appkit';
import { applyEdits, MAX_EDITS, MAX_PATH_LENGTH, MAX_VALUE_LENGTH } from '../apply-edit';
import { hasEditableValues } from '../../shared/walk';
import { explain, setupHelp, setupTemplate, type Column, type SetupHelp, type Tables } from '../first-run';

/**
 * Every SQL statement the app runs.
 *
 * Deliberately server routes rather than `config/queries/*.sql` files:
 *
 *  - AppKit does not interpolate environment variables into query files
 *    (`processQueryParams` special-cases only `:workspaceId`), and a table name
 *    cannot be a bound parameter, so a query file would have to hardcode the
 *    table. Here it comes from one env var.
 *  - Any file in `config/queries` is callable from the browser with arbitrary
 *    parameters, which would make the approver column of an audit trail
 *    forgeable. The approver is read from the request headers instead.
 *  - Keeping SQL out of query files also avoids typegen, which runs `DESCRIBE`
 *    as the app's service principal even for an OBO app and fails the build on
 *    a cold cache if that principal cannot read the table.
 *
 * Reads and writes both run as the signed-in user via `asUser(req)`, so Unity
 * Catalog applies the reviewer's own grants.
 */

/** Table names are identifiers, so they cannot be bound as parameters. */
const QUALIFIED_NAME = /^[A-Za-z0-9_]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$/;

/**
 * The queue is a flat list, not a paginated one, so it is bounded here rather
 * than left to scan the whole table. For a larger corpus, point INPUT_TABLE at
 * a view that filters to the slice a reviewer should work through.
 */
const QUEUE_LIMIT = 1000;

/** One env var names the input; the two outputs follow by convention. */
function tables(): Tables | null {
  const input = process.env.INPUT_TABLE;
  if (!input || !QUALIFIED_NAME.test(input)) return null;
  return { input, log: `${input}_approved_log`, approved: `${input}_approved` };
}

const ApproveBody = z.object({
  id: z.string().min(1).max(MAX_PATH_LENGTH),
  /**
   * Only the values the approver changed, keyed by the path the walker emits.
   * Bounded here and then checked against the server's own copy of the
   * document in `applyEdits`, because the client is the only source of a path.
   */
  edits: z
    .record(z.string().max(MAX_PATH_LENGTH), z.string().max(MAX_VALUE_LENGTH))
    .refine((e) => Object.keys(e).length <= MAX_EDITS, {
      message: `At most ${MAX_EDITS} edits per approval`,
    }),
});

/** What `asUser(req)` returns: plugins scoped to the caller. It has no `asUser` of its own. */
interface UserScopedAnalytics {
  analytics: { query(statement: string, parameters?: Record<string, unknown>): Promise<unknown> };
}

/**
 * The slice of AppKit these routes use. Every query goes through `asUser(req)`,
 * so there is deliberately no top-level `analytics` here: a route that tried to
 * query as the service principal would not type-check.
 */
interface AppKitWithAnalytics {
  asUser(req: Request): UserScopedAnalytics;
  server: { extend(fn: (app: Application) => void): void };
}

/**
 * `to_json(...)` returns a STRING, but AppKit hands it over already parsed in
 * some cases, so accept either rather than assuming one. Getting this wrong is
 * silent: the value is present, just not the type you asserted.
 */
function asObject(v: unknown): unknown {
  if (v === null || v === undefined) return null;
  if (typeof v === 'string') {
    try {
      return JSON.parse(v) as unknown;
    } catch {
      return null;
    }
  }
  return v;
}

/** Rows come back shaped by the SQL driver; normalise to plain objects. */
function rows(result: unknown): Record<string, unknown>[] {
  const r = result as { result?: { data_array?: unknown[][] }; data?: unknown[] } | unknown[];
  if (Array.isArray(r)) return r as Record<string, unknown>[];
  if (Array.isArray((r as { data?: unknown[] }).data)) {
    return (r as { data: Record<string, unknown>[] }).data;
  }
  return [];
}

/**
 * Attribution is never a knob. A deployed app always has the header; local
 * development has no proxy, so it falls back to a marked identity rather than
 * silently recording an empty approver.
 */
function approverOf(req: Request): string | null {
  const header = req.header('X-Forwarded-Email') ?? req.header('X-Forwarded-Preferred-Username');
  if (header) return header;
  return process.env.NODE_ENV === 'development' ? 'local-dev@localhost' : null;
}

/**
 * The setup SQL for a missing log or view, shaped by the input's columns. Read
 * from information_schema as the signed-in user, so it sees exactly what they
 * can; nothing here creates anything.
 */
async function describeSetup(asUser: () => UserScopedAnalytics, t: Tables): Promise<SetupHelp> {
  const template = setupTemplate();
  if (!template) return { kind: 'unknown' };
  const [catalog, schema, table] = t.input.split('.');
  // Never throws: it runs inside a route's catch block, so anything escaping
  // here would leave the request without a response. That includes `asUser`,
  // which throws when the forwarded token is missing.
  try {
    const user = asUser();
    // The catalog is an identifier, so it can't be a parameter. QUALIFIED_NAME
    // already limits it to letters, digits and underscores.
    const result = await user.analytics.query(
      // noscan: databricks.js.sql-injection.template-literal -- only the catalog/schema/table identifiers from INPUT_TABLE (validated as letters, digits, underscores) are interpolated; values are bound parameters
      `
      SELECT column_name AS name, data_type AS type
      FROM \`${catalog}\`.information_schema.columns
      WHERE table_schema = lower(:schema) AND table_name = lower(:table)
      ORDER BY ordinal_position
    `,
      { schema: sql.string(schema), table: sql.string(table) }
    );
    const columns: Column[] = rows(result).map((r) => ({ name: String(r.name), type: String(r.type) }));
    return setupHelp(t.input, columns, template);
  } catch (err) {
    console.error('Failed to read the input columns:', err);
    return { kind: 'unknown' };
  }
}

export function setupReviewRoutes(appkit: AppKitWithAnalytics) {
  appkit.server.extend((app) => {
    /** Review queue: every document, pending first. */
    app.get('/api/documents', async (req, res) => {
      const t = tables();
      if (!t) {
        res.status(500).json({ error: 'INPUT_TABLE must be set to a catalog.schema.table name' });
        return;
      }
      try {
        // The view has one row per input document, so no join is needed here.
        // noscan: databricks.js.sql-injection.template-literal, databricks.ts.sql-injection.template-literal -- only the catalog/schema/table identifiers from INPUT_TABLE (validated as letters, digits, underscores) are interpolated; values are bound parameters
        const result = await appkit.asUser(req).analytics.query(`
          SELECT id,
                 approval_count > 0 AS approved,
                 CAST(latest_approved_at AS STRING) AS approved_at,
                 approval_count
          FROM ${t.approved}
          ORDER BY approved ASC, id ASC
          LIMIT ${QUEUE_LIMIT}
        `);
        res.json(rows(result));
      } catch (err) {
        console.error('Failed to list documents:', err);
        const { status, error, needsSetup } = explain(err, t);
        // The queue is the first call a fresh install makes, so it is the one
        // that carries the setup SQL.
        const setup = needsSetup ? await describeSetup(() => appkit.asUser(req), t) : undefined;
        res.status(status).json({ error, setup });
      }
    });

    /**
     * One document, as raw JSON. The client walks the shape, which is why this
     * works for any AI function output without the server knowing the schema.
     */
    app.get('/api/document', async (req, res) => {
      const t = tables();
      if (!t) {
        res.status(500).json({ error: 'INPUT_TABLE must be set to a catalog.schema.table name' });
        return;
      }
      const id = typeof req.query.id === 'string' ? req.query.id : '';
      if (!id) {
        res.status(400).json({ error: 'id is required' });
        return;
      }
      try {
        const result = await appkit.asUser(req).analytics.query(
          // noscan: databricks.js.sql-injection.template-literal -- only the catalog/schema/table identifiers from INPUT_TABLE (validated as letters, digits, underscores) are interpolated; values are bound parameters
          `
          SELECT to_json(v.response)          AS response,
                 to_json(v.latest_approved_response) AS approved_response,
                 CAST(v.latest_approved_at AS STRING)   AS approved_at,
                 v.latest_approver                      AS approver,
                 v.approval_count
          FROM ${t.approved} v
          WHERE v.id = :id
        `,
          { id: sql.string(id) }
        );
        const row = rows(result)[0];
        if (!row) {
          res.status(404).json({ error: 'Document not found' });
          return;
        }
        res.json(row);
      } catch (err) {
        console.error('Failed to load document:', err);
        const { status, error } = explain(err, t);
        res.status(status).json({ error });
      }
    });

    /**
     * Approve: overlay the approver's edits onto the model's response and append
     * the whole thing to the log. The client sends only what it changed, so it
     * can neither invent metadata nor name the approver.
     */
    app.post('/api/approve', async (req, res) => {
      const t = tables();
      if (!t) {
        res.status(500).json({ error: 'INPUT_TABLE must be set to a catalog.schema.table name' });
        return;
      }
      const approver = approverOf(req);
      if (!approver) {
        res.status(401).json({ error: 'No authenticated user on the request' });
        return;
      }
      const parsed = ApproveBody.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ error: 'Invalid approval payload' });
        return;
      }
      const { id: documentId, edits } = parsed.data;

      try {
        const user = appkit.asUser(req);
        // Every approval is an independent review of the model's own output, so
        // the base is always `response`, never a previous approval. Two
        // reviewers of one document produce two comparable opinions rather than
        // one building on the other; the log keeps both.
        const current = await user.analytics.query(
          // noscan: databricks.js.sql-injection.template-literal, databricks.ts.sql-injection.template-literal -- only the catalog/schema/table identifiers from INPUT_TABLE (validated as letters, digits, underscores) are interpolated; values are bound parameters
          `
          SELECT to_json(response) AS base
          FROM ${t.approved}
          WHERE id = :id
        `,
          { id: sql.string(documentId) }
        );
        const found = rows(current);
        if (found.length === 0) {
          res.status(404).json({ error: 'Document not found' });
          return;
        }
        const approved = asObject(found[0]?.base);
        // A failed AI call leaves nothing to review; approving it would log
        // the failure as agreed. The form disables Approve for the same case.
        if (!hasEditableValues(approved)) {
          res.status(400).json({ error: 'This document has no values to approve' });
          return;
        }
        const rejected = applyEdits(approved, edits);
        if (rejected !== null) {
          res.status(400).json({
            error: `"${rejected}" was not saved: only values shown in the form can be edited, and a number or true/false must be written as one (for example 12.5)`,
          });
          return;
        }

        await user.analytics.query(
          // noscan: databricks.js.sql-injection.template-literal, databricks.ts.sql-injection.template-literal -- only the catalog/schema/table identifiers from INPUT_TABLE (validated as letters, digits, underscores) are interpolated; values are bound parameters
          `
          INSERT INTO ${t.log} (id, approver, approved_at, approved_response)
          SELECT :id, :approver, current_timestamp(), parse_json(:approved_response)
        `,
          {
            id: sql.string(documentId),
            approver: sql.string(approver),
            approved_response: sql.string(JSON.stringify(approved)),
          }
        );
        res.json({ id: documentId, approver, changed: Object.keys(edits).length });
      } catch (err) {
        console.error('Failed to approve:', err);
        const { status, error } = explain(err, t);
        res.status(status).json({ error });
      }
    });
  });
}
