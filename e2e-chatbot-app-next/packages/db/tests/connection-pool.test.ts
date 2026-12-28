import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

// Mock the network and Postgres driver, keeping auth, URL resolution, pool
// management and Drizzle real. No server or workspace credentials are needed.
test('concurrent refreshes share one pool and cannot restore old credentials', async () => {
  const originalEnv = { ...process.env };
  const originalFetch = globalThis.fetch;
  const originalNow = Date.now;
  let now = 2_000_000_000_000;
  Date.now = () => now;
  Object.assign(process.env, {
    DATABRICKS_HOST: 'https://workspace.example.com',
    DATABRICKS_CLIENT_ID: 'test-client',
    DATABRICKS_CLIENT_SECRET: 'test-secret',
    LAKEBASE_INSTANCE_NAME: 'bound-instance',
    PGHOST: 'database.example.com',
    PGDATABASE: 'test',
    PGUSER: 'test-principal',
    POSTGRES_URL: '',
  });
  let credentialCalls = 0;
  let delayCredential: Promise<void> = Promise.resolve();
  let credentialStarted = () => {};
  globalThis.fetch = async (input) => {
    if (String(input).endsWith('/oidc/v1/token')) {
      return Response.json({
        access_token: 'workspace-token',
        expires_in: 3600,
      });
    }
    assert.ok(String(input).endsWith('/api/2.0/database/credentials'));
    const token = `database-token-${++credentialCalls}`;
    const expiration_time = new Date(now + 120_000).toISOString();
    credentialStarted();
    await delayCredential;
    return Response.json({ token, expiration_time });
  };
  const pools: { url: string; ends: number; finishEnd: () => void }[] = [];
  const driver = mock.module('postgres', {
    defaultExport: (url: string) => {
      let finishEnd = () => {};
      const ended = new Promise<void>((resolve) => {
        finishEnd = resolve;
      });
      const state = { url, ends: 0, finishEnd };
      pools.push(state);
      const sql = Object.assign(
        (...args: unknown[]) =>
          Array.isArray(args[0]) ? Promise.resolve([]) : args[0],
        {
          options: { parsers: {}, serializers: {} },
          end: () => {
            state.ends++;
            return ended;
          },
        },
      );
      return sql;
    },
  });
  try {
    const { getDb } = await import('../src/connection-pool');
    const first = await getDb();
    assert.equal(pools.length, 1);
    now += 61_000;
    const refreshed = await Promise.all(
      Array.from({ length: 20 }, () => getDb()),
    );
    assert.equal(pools.length, 2);
    assert.equal(pools[0].ends, 1);
    assert.notEqual(refreshed[0].$client, first.$client);
    assert.ok(refreshed.every((db) => db.$client === refreshed[0].$client));
    assert.equal(new URL(pools[1].url).password, 'database-token-2');
    // The old end() is still pending, but the replacement is already usable.
    assert.equal((await getDb()).$client, refreshed[0].$client);

    now += 61_000;
    let release = () => {};
    delayCredential = new Promise<void>((resolve) => {
      release = resolve;
    });
    const started = new Promise<void>((resolve) => {
      credentialStarted = resolve;
    });
    const olderRequest = getDb();
    await started;
    now += 61_000;
    const newerRequest = getDb();
    release();
    const [older, newer] = await Promise.all([olderRequest, newerRequest]);
    assert.equal(older.$client, newer.$client);
    assert.equal(pools.length, 3);
    const newest = await getDb();
    assert.equal(new URL(pools[3].url).password, 'database-token-4');
    assert.notEqual(newest.$client, older.$client);
    assert.ok(pools.slice(0, -1).every((pool) => pool.ends === 1));
    assert.equal(pools.at(-1)?.ends, 0);
  } finally {
    for (const pool of pools) pool.finishEnd();
    driver.restore();
    globalThis.fetch = originalFetch;
    Date.now = originalNow;
    process.env = originalEnv;
  }
});
