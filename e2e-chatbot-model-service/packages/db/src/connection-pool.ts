/**
 * Database connection pooling using centralized Databricks authentication
 */
import { drizzle } from 'drizzle-orm/postgres-js';
import type postgres from 'postgres';
import * as schema from './schema';
import { getConnectionUrl, getSchemaName } from './connection';

// Connection pool management
let sqlConnection: postgres.Sql | null = null;
let currentConnectionUrl: string | null = null;

async function refreshConnection(): Promise<postgres.Sql> {
  const { default: postgres } = await import('postgres');
  // Resolve once so the pool and its rotation check use the same credential.
  const connectionUrl = await getConnectionUrl();

  // If we have a connection but the token has changed, we need to recreate the connection
  // This ensures we're always using a valid token
  if (sqlConnection && currentConnectionUrl !== connectionUrl) {
    console.log('[DB Pool] Token changed, closing existing connection pool');
    const stale = sqlConnection;
    sqlConnection = null;
    currentConnectionUrl = null;
    // Drain in-flight work without blocking requests that can use the fresh pool.
    void stale.end().catch(() => {
      console.warn('[DB Pool] Failed to close the previous connection pool');
    });
  }

  // Create a new connection if needed
  if (!sqlConnection) {
    sqlConnection = postgres(connectionUrl, {
      max: 10, // connection pool size
      idle_timeout: 20, // close idle connections after 20 seconds
      connect_timeout: 10,
      // Important: Set max_lifetime to ensure connections don't outlive the token
      // OAuth tokens typically expire in 1 hour, we'll refresh connections more frequently
      max_lifetime: 60 * 10, // 10 minutes max connection lifetime
    });

    currentConnectionUrl = connectionUrl;
    console.log('[DB Pool] Created new connection pool with fresh OAuth token');
  }

  return sqlConnection;
}

let connectionRequest: Promise<postgres.Sql> | null = null;

function getConnection(): Promise<postgres.Sql> {
  // Serialize URL resolution and rotation so a delayed old credential cannot
  // replace a newer pool, and concurrent callers share the same replacement.
  if (!connectionRequest) {
    connectionRequest = refreshConnection().finally(() => {
      connectionRequest = null;
    });
  }
  return connectionRequest;
}

// Export a function to get the Drizzle instance with fresh connection
export async function getDb() {
  const sql = await getConnection();

  // Set the search_path to include our custom schema
  const schemaName = getSchemaName();
  if (schemaName !== 'public') {
    try {
      await sql`SET search_path TO ${sql(schemaName)}, public`;
      console.log(
        `[DB Pool] Set search_path to include schema '${schemaName}'`,
      );
    } catch (error) {
      const errorMessage =
        error instanceof Error ? error.message : String(error);
      console.error(
        "[DB Pool] Failed to set search_path for '%s':",
        schemaName,
        errorMessage,
      );
      // Don't throw - continue anyway
    }
  }

  return drizzle(sql, { schema });
}
