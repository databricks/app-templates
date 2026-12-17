import { readFileSync } from 'node:fs';
import path from 'node:path';
import { AuthenticationError } from '@databricks/appkit';
import type { Column, SetupHelp } from '../shared/setup-help';

export type { Column, SetupHelp };

/**
 * What a fresh install runs into, turned into something the user can act on.
 *
 * Kept free of request handling so the messages can be unit-tested against the
 * error text the warehouse actually returns.
 */

export interface Tables {
  input: string;
  log: string;
  approved: string;
}

export interface Explained {
  status: number;
  error: string;
  /** The approval log or view is missing: the caller can attach the setup SQL. */
  needsSetup?: boolean;
}

/**
 * Whether an error message is about one of our objects.
 *
 * Spark quotes each part of a name (`` `cat`.`schema`.`table` ``) and Unity
 * Catalog reports names in lower case, so a plain `includes` of the configured
 * name never matches. Compare with the backticks removed, case-insensitively.
 */
function mentions(message: string, name: string): boolean {
  return message.replace(/`/g, '').toLowerCase().includes(name.toLowerCase());
}

export function explain(err: unknown, t: Tables): Explained {
  const message = err instanceof Error ? err.message : String(err);

  if (err instanceof AuthenticationError || /x-forwarded-access-token|missing token/i.test(message)) {
    return {
      status: 401,
      error: 'Your session has no forwarded user token. Reload the app to sign in again.',
    };
  }

  if (/TABLE_OR_VIEW_NOT_FOUND|cannot be found|does not exist/i.test(message)) {
    // Name the object the error is actually about: the log and the view are
    // created together by setup, the input table is the user's own. The log is
    // checked first because the view's name is a prefix of it.
    //
    // Unity Catalog reports an object the caller can't access the same way as
    // one that doesn't exist, and every query runs as the signed-in user, so
    // "not found" can also mean "no access". The messages say so.
    const missing = mentions(message, t.log) ? t.log : mentions(message, t.approved) ? t.approved : null;
    if (missing) {
      return {
        status: 500,
        error: `${missing} does not exist, or you can't access it. If setup hasn't been run for ${t.input}, run setup/setup.sql for it.`,
        needsSetup: true,
      };
    }
    return {
      status: 500,
      error: `${t.input} does not exist, or you can't access it. Bind the app's \`table\` resource to a table or view with an id column and a VARIANT response column.`,
    };
  }

  if (/PERMISSION_DENIED|does not have permission|INSUFFICIENT_PERMISSIONS/i.test(message)) {
    // Which grant is missing depends on the statement that failed, so name the
    // object in the error rather than always blaming INPUT_TABLE. Longest name
    // first, since the input's name is a prefix of the other two.
    const object = [t.log, t.approved, t.input].find((name) => mentions(message, name));
    const needed =
      object === t.log
        ? `MODIFY and SELECT on ${t.log}`
        : object
          ? `SELECT on ${object}`
          : `CAN USE on the SQL warehouse, and SELECT on ${t.input}`;
    return {
      status: 403,
      error: `You are missing ${needed}. Queries run as the signed-in user, so Unity Catalog grants apply to you, not to the app.`,
    };
  }

  // Anything else: the detail is in the server log, not in the response.
  return { status: 500, error: 'The query failed. Check the app logs for the details.' };
}

const isVariant = (c: Column) => c.type.toUpperCase() === 'VARIANT';

/** A column name as SQL: bare if it is a plain identifier, else backtick-quoted. */
const ident = (name: string) => (/^[A-Za-z_][A-Za-z0-9_]*$/.test(name) ? name : `\`${name.replace(/`/g, '``')}\``);

/** setup.sql with the names substituted and the comment-only lines dropped. */
export function fillSetupSql(template: string, input: string): string {
  const leaf = input.split('.').pop() ?? input;
  // `replace` with /g rather than `replaceAll`: the server compiles against ES2020.
  return template
    .replace(/<INPUT_TABLE>/g, input)
    .replace(/<INPUT_LEAF>/g, leaf)
    .split('\n')
    .filter((line) => !/^\s*--/.test(line))
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

/**
 * A view that maps the input onto `id` + `response`.
 *
 * Fills a column in only when there is one obvious choice: `path` is the key
 * `read_files` produces, and a single VARIANT column can only be the output.
 * With two (an output and an error column, say) it leaves a placeholder and
 * lists them, because guessing wrong produces a view that looks fine and
 * reviews the wrong thing.
 */
export function renameViewSql(input: string, columns: Column[]): string {
  // Names compare case-insensitively, as Unity Catalog does, but are written
  // out as the table has them.
  const named = (wanted: string, from: Column[]) => from.find((c) => c.name.toLowerCase() === wanted);
  const keyColumn = named('id', columns) ?? named('path', columns);
  const key = keyColumn ? ident(keyColumn.name) : '<key column>';

  const variants = columns.filter(isVariant);
  const outputColumn = named('response', variants) ?? (variants.length === 1 ? variants[0] : undefined);
  const output = outputColumn ? ident(outputColumn.name) : '<VARIANT column>';

  const lines: string[] = [];
  if (output === '<VARIANT column>') {
    lines.push(
      variants.length
        ? `-- Pick the AI function output from: ${variants.map((c) => c.name).join(', ')}`
        : `-- ${input} has no VARIANT column: response must hold the AI function's VARIANT output.`
    );
  }
  lines.push(`CREATE VIEW ${input}_review AS`, `SELECT ${key} AS id, ${output} AS response`, `FROM ${input};`);
  return lines.join('\n');
}

export function setupHelp(input: string, columns: Column[], template: string): SetupHelp {
  // Every table has at least one column, so none means the input isn't visible.
  if (columns.length === 0) return { kind: 'no-input' };
  const hasId = columns.some((c) => c.name.toLowerCase() === 'id');
  const hasResponse = columns.some((c) => c.name.toLowerCase() === 'response' && isVariant(c));
  if (hasId && hasResponse) return { kind: 'setup', sql: fillSetupSql(template, input) };
  return { kind: 'columns', found: columns, sql: renameViewSql(input, columns) };
}

let cachedTemplate: string | null | undefined;

/**
 * setup/setup.sql, the same file `npm run setup` runs, so the two can't drift.
 * Read relative to the working directory, which is the app root both under
 * `npm run dev` and in a deployed app. `null` if the file isn't there.
 */
export function setupTemplate(): string | null {
  if (cachedTemplate === undefined) {
    try {
      cachedTemplate = readFileSync(path.join(process.cwd(), 'setup', 'setup.sql'), 'utf8');
    } catch {
      cachedTemplate = null;
    }
  }
  return cachedTemplate;
}
