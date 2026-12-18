import assert from 'node:assert/strict';
import { test } from 'node:test';
import { getLakebaseToken } from '../src/lakebase-auth';
import { getConnectionUrl } from '../../db/src/connection';

// HTTP fixtures reproduce the bound principal's restricted instance listing.
test('existing apps use workspace OAuth only when instance discovery fails', async () => {
  const originalEnv = { ...process.env };
  const originalFetch = globalThis.fetch;
  const originalNow = Date.now;
  const originalWarn = console.warn;
  let now = 2_000_000_000_000;
  Date.now = () => now;
  Object.assign(process.env, {
    DATABRICKS_HOST: 'https://legacy-workspace.example.com',
    DATABRICKS_CLIENT_ID: 'test-client',
    DATABRICKS_CLIENT_SECRET: 'test-secret',
    DATABRICKS_WORKSPACE_ID: '',
    LAKEBASE_INSTANCE_NAME: '',
    PGHOST: 'database.example.com',
    PGDATABASE: 'test',
    PGUSER: 'test-principal',
    POSTGRES_URL: '',
  });
  const warnings: string[] = [];
  console.warn = (message: string) => warnings.push(message);
  let discovery: 'empty' | 'forbidden' | 'error' | 'available' = 'empty';
  let credentialStatus = 200;
  let workspaceCalls = 0;
  let credentialCalls = 0;
  let discoveryCalls = 0;
  let expectedInstance = 'explicit-instance';
  globalThis.fetch = async (input, init) => {
    const url = String(input);
    if (url.endsWith('/oidc/v1/token')) {
      return Response.json({
        access_token: `workspace-${++workspaceCalls}`,
        expires_in: 120,
      });
    }
    if (url.includes('/api/2.0/database/instances?')) {
      discoveryCalls++;
      if (discovery === 'error') throw new TypeError('discovery unavailable');
      if (discovery === 'forbidden') return Response.json({}, { status: 403 });
      return Response.json({
        database_instances:
          discovery === 'available'
            ? [
                {
                  name: expectedInstance,
                  read_write_dns: 'database.example.com',
                },
              ]
            : [],
      });
    }
    assert.ok(url.endsWith('/api/2.0/database/credentials'));
    assert.deepEqual(JSON.parse(String(init?.body)).instance_names, [
      expectedInstance,
    ]);
    credentialCalls++;
    return Response.json(
      {
        token: `scoped-${credentialCalls}`,
        expiration_time: new Date(now + 120_000).toISOString(),
      },
      { status: credentialStatus },
    );
  };
  try {
    for (const mode of ['empty', 'forbidden', 'error'] as const) {
      discovery = mode;
      now += 300_000;
      const tokens = await Promise.all(
        Array.from({ length: 10 }, () => getLakebaseToken()),
      );
      assert.deepEqual(tokens, Array(10).fill(`workspace-${workspaceCalls}`));
      assert.equal(
        new URL(await getConnectionUrl()).password,
        `workspace-${workspaceCalls}`,
      );
      assert.equal(credentialCalls, 0);
    }
    assert.equal(discoveryCalls, 3);
    assert.equal(workspaceCalls, 3);
    assert.equal(warnings.length, 1);
    assert.match(warnings[0], /Using workspace OAuth for compatibility/);
    assert.ok(!warnings[0].includes('workspace-3'));

    now += 100_000;
    assert.equal(await getLakebaseToken(), 'workspace-4');
    assert.equal(discoveryCalls, 3);

    // Explicit names bypass restricted listing and credential errors stay errors.
    process.env.LAKEBASE_INSTANCE_NAME = expectedInstance;
    now += 300_000;
    assert.equal(await getLakebaseToken(), 'scoped-1');
    assert.equal(discoveryCalls, 3);
    credentialStatus = 404;
    now += 120_000;
    await assert.rejects(getLakebaseToken(), /404/);
    assert.equal(warnings.length, 1);

    // Retrying discovery can recover without restarting the app.
    process.env.LAKEBASE_INSTANCE_NAME = '';
    credentialStatus = 200;
    discovery = 'available';
    expectedInstance = 'discovered-instance';
    assert.equal(await getLakebaseToken(), 'scoped-3');
    assert.equal(discoveryCalls, 4);
    now += 120_000;
    credentialStatus = 403;
    await assert.rejects(getLakebaseToken(), /403/);
    assert.equal(warnings.length, 1);
  } finally {
    globalThis.fetch = originalFetch;
    Date.now = originalNow;
    console.warn = originalWarn;
    process.env = originalEnv;
  }
});
