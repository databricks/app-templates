import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { explain, fillSetupSql, renameViewSql, setupHelp, type Column } from './first-run';

const t = {
  input: 'main.docs.extracted',
  log: 'main.docs.extracted_approved_log',
  approved: 'main.docs.extracted_approved',
};

/** Spark's own wording, as the warehouse returns it: every name part in backticks. */
const notFound = (quoted: string) =>
  new Error(
    `Statement failed: [TABLE_OR_VIEW_NOT_FOUND] The table or view ${quoted} cannot be found. Verify the spelling and correctness of the schema and catalog. SQLSTATE: 42P01; line 6 pos 15`
  );

describe('explain: missing objects', () => {
  it('names the view when the view is missing, with the backticks Spark adds', () => {
    const r = explain(notFound('`main`.`docs`.`extracted_approved`'), t);
    expect(r.error).toContain('main.docs.extracted_approved does not exist');
    expect(r.error).not.toContain('_approved_log');
    expect(r.needsSetup).toBe(true);
  });

  it('names the log when the log is missing, although the view is a prefix of it', () => {
    const r = explain(notFound('`main`.`docs`.`extracted_approved_log`'), t);
    expect(r.error).toContain('main.docs.extracted_approved_log does not exist');
    expect(r.needsSetup).toBe(true);
  });

  it('says a missing object may be an access problem, since UC reports both the same way', () => {
    expect(explain(notFound('`main`.`docs`.`extracted_approved`'), t).error).toContain("or you can't access it");
  });

  it('blames the input only when the input is what is missing', () => {
    const r = explain(notFound('`main`.`docs`.`extracted`'), t);
    expect(r.error).toContain('main.docs.extracted does not exist');
    expect(r.needsSetup).toBeUndefined();
  });

  it('matches whatever the case of INPUT_TABLE, since Unity Catalog reports names in lower case', () => {
    const mixed = {
      input: 'Main.Docs.Extracted',
      log: 'Main.Docs.Extracted_approved_log',
      approved: 'Main.Docs.Extracted_approved',
    };
    const r = explain(notFound('`main`.`docs`.`extracted_approved`'), mixed);
    expect(r.error).toContain('Main.Docs.Extracted_approved does not exist');
    expect(r.needsSetup).toBe(true);
  });

  it('still matches an unquoted name', () => {
    expect(explain(new Error('Table main.docs.extracted_approved does not exist'), t).needsSetup).toBe(true);
  });
});

describe('explain: permissions', () => {
  const denied = (quoted: string, privilege: string) =>
    new Error(
      `[INSUFFICIENT_PERMISSIONS] Insufficient privileges: User does not have ${privilege} on Table '${quoted}'.`
    );

  it('asks for MODIFY on the log when an approval cannot be written', () => {
    const r = explain(denied('`main`.`docs`.`extracted_approved_log`', 'MODIFY'), t);
    expect(r.status).toBe(403);
    expect(r.error).toContain('MODIFY and SELECT on main.docs.extracted_approved_log');
  });

  it('asks for SELECT on the view, not on the input, when the view is unreadable', () => {
    const r = explain(denied('`main`.`docs`.`extracted_approved`', 'SELECT'), t);
    expect(r.error).toContain('SELECT on main.docs.extracted_approved.');
  });

  it('falls back to the warehouse and the input when no object is named', () => {
    const r = explain(new Error('PERMISSION_DENIED: no access'), t);
    expect(r.error).toContain('CAN USE on the SQL warehouse, and SELECT on main.docs.extracted');
  });
});

describe('explain: anything else', () => {
  it('keeps the detail out of the response', () => {
    const r = explain(new Error('[PARSE_SYNTAX_ERROR] something internal'), t);
    expect(r).toEqual({ status: 500, error: 'The query failed. Check the app logs for the details.' });
  });
});

const template = readFileSync(path.join(__dirname, '..', 'setup', 'setup.sql'), 'utf8');
const col = (name: string, type: string): Column => ({ name, type });

describe('setup SQL', () => {
  it('fills in every placeholder and keeps the input check first', () => {
    const sql = fillSetupSql(template, 'main.docs.extracted');
    expect(sql).not.toMatch(/<INPUT_(TABLE|LEAF)>/);
    expect(sql).not.toMatch(/^\s*--/m);
    expect(sql.indexOf('LIMIT 0')).toBeLessThan(sql.indexOf('CREATE TABLE'));
    expect(sql).toContain('CREATE TABLE IF NOT EXISTS main.docs.extracted_approved_log');
    expect(sql).toContain('CONSTRAINT extracted_approved_log_pk');
    expect(sql).toContain('CREATE OR REPLACE VIEW main.docs.extracted_approved AS');
  });

  it('offers setup when the input already has id and a VARIANT response (AI Function task output)', () => {
    const help = setupHelp(
      'main.docs.extracted',
      [col('id', 'STRING'), col('response', 'VARIANT'), col('error', 'VARIANT')],
      template
    );
    expect(help.kind).toBe('setup');
  });

  it('offers a renaming view when the columns differ, filled in when the choice is clear', () => {
    const help = setupHelp(
      'main.docs.extracted',
      [col('path', 'STRING'), col('extracted', 'VARIANT'), col('title', 'STRING')],
      template
    );
    expect(help.kind).toBe('columns');
    expect(help.kind === 'columns' && help.sql).toBe(
      'CREATE VIEW main.docs.extracted_review AS\nSELECT path AS id, extracted AS response\nFROM main.docs.extracted;'
    );
  });

  it('does not treat a STRING response as the output', () => {
    expect(setupHelp('main.docs.x', [col('id', 'STRING'), col('response', 'STRING')], template).kind).toBe('columns');
  });

  it('leaves a placeholder and lists the candidates when there are two VARIANT columns', () => {
    const sql = renameViewSql('main.docs.parsed', [
      col('path', 'STRING'),
      col('parsed', 'VARIANT'),
      col('parse_error', 'VARIANT'),
    ]);
    expect(sql).toContain('-- Pick the AI function output from: parsed, parse_error');
    expect(sql).toContain('SELECT path AS id, <VARIANT column> AS response');
  });

  it('leaves the key as a placeholder when there is neither id nor path', () => {
    expect(renameViewSql('main.docs.x', [col('doc_key', 'STRING'), col('out', 'VARIANT')])).toContain(
      'SELECT <key column> AS id, out AS response'
    );
  });

  it('matches column names case-insensitively but writes them as the table has them', () => {
    const sql = renameViewSql('main.docs.x', [
      col('Path', 'STRING'),
      col('Response', 'VARIANT'),
      col('error', 'VARIANT'),
    ]);
    expect(sql).toContain('SELECT Path AS id, Response AS response');
    expect(sql).not.toContain('Pick the AI function output');
  });

  it('quotes a column name that is not a plain identifier', () => {
    expect(renameViewSql('main.docs.x', [col('file path', 'STRING'), col('out`put', 'VARIANT')])).toContain(
      'SELECT <key column> AS id, `out``put` AS response'
    );
    expect(renameViewSql('main.docs.x', [col('id', 'STRING'), col('ai-output', 'VARIANT')])).toContain(
      'SELECT id AS id, `ai-output` AS response'
    );
  });

  it('reports a missing or unreadable input when no columns come back', () => {
    expect(setupHelp('main.docs.x', [], template)).toEqual({ kind: 'no-input' });
  });
});
