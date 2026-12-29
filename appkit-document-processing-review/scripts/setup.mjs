/**
 * Creates the two output objects for whatever INPUT_TABLE points at, by running
 * setup/setup.sql with the names substituted.
 *
 * Runs as *you*, not as the app's service principal, so the app never needs
 * CREATE on your schema: it only ever reads the input and appends to the log.
 */
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';

const input = process.env.INPUT_TABLE;
const warehouse = process.env.DATABRICKS_WAREHOUSE_ID;
const profile = process.env.DATABRICKS_CONFIG_PROFILE;

if (!input || !/^[A-Za-z0-9_]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$/.test(input)) {
  console.error('INPUT_TABLE must be set to a catalog.schema.table name');
  process.exit(1);
}
if (!warehouse) {
  console.error('DATABRICKS_WAREHOUSE_ID must be set');
  process.exit(1);
}

const leaf = input.split('.').pop();
const sql = readFileSync(new URL('../setup/setup.sql', import.meta.url), 'utf8')
  .replaceAll('<INPUT_TABLE>', input)
  .replaceAll('<INPUT_LEAF>', leaf);

// Statements are separated by ";\n" at the start of a line, so a semicolon
// inside a COMMENT string cannot split one in half.
const statements = sql
  .split(/;\s*\n(?=(?:--|CREATE))/)
  .map((s) => s.replace(/;\s*$/, '').trim())
  .filter((s) => s && !/^(--[^\n]*\n?)*$/.test(s));

for (const statement of statements) {
  const args = ['api', 'post', '/api/2.0/sql/statements'];
  if (profile) args.push('-p', profile);
  args.push('--json', JSON.stringify({ warehouse_id: warehouse, statement, wait_timeout: '50s' }));
  const out = execFileSync('databricks', args, { encoding: 'utf8' });
  const { status } = JSON.parse(out);
  // Matched with comment lines removed, since a comment can quote a CREATE, and
  // with `IF NOT EXISTS` skipped explicitly, since otherwise `IF` is read as the name.
  const name = statement
    .replace(/^\s*--.*$/gm, '')
    .match(/CREATE (?:OR REPLACE )?(TABLE|VIEW) (?:IF NOT EXISTS )?([\w.]+)/i);
  console.log(`${status.state}  ${name ? name[1] + ' ' + name[2] : `check ${input}`}`);
  if (status.state !== 'SUCCEEDED') {
    console.error(JSON.stringify(status.error ?? status, null, 2));
    // The input check is the only statement that is not a CREATE. Only a
    // column or type error means the columns are wrong; anything else (a grant,
    // a missing table, a warehouse still starting) is shown above as it is.
    if (!name && /UNRESOLVED_COLUMN|DATATYPE_MISMATCH/.test(status.error?.message ?? '')) {
      console.error(
        `\n${input} needs an \`id\` column and a VARIANT \`response\` column. Point INPUT_TABLE at a view that renames yours:\n` +
          // noscan: databricks.js.sql-injection.template-literal, databricks.ts.sql-injection.template-literal -- prints setup SQL for the user to run; nothing is executed
          `  CREATE VIEW ${input}_review AS SELECT <key column> AS id, <VARIANT column> AS response FROM ${input}`
      );
    }
    process.exit(1);
  }
}
