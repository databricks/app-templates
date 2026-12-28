import { randomUUID } from 'node:crypto';
import { getHostUrl } from '@databricks/chatbot-utils';
import {
  getAuthMethod,
  getCachedCliHost,
  getCachedCliWorkspaceId,
  getDatabricksToken,
  getDatabricksUserIdentity,
} from './databricks-auth';

let cachedCredential: {
  token: string;
  expiresAt: number;
  workspaceFallback?: boolean;
} | null = null;
let credentialRequest: Promise<string> | null = null;
let warnedAboutWorkspaceFallback = false;

let cachedInstance: {
  workspaceHost: string;
  pgHost: string;
  name: string;
} | null = null;

async function getLakebaseInstanceName(
  host: string,
  headers: Record<string, string>,
): Promise<string | null> {
  if (process.env.LAKEBASE_INSTANCE_NAME) {
    return process.env.LAKEBASE_INSTANCE_NAME;
  }
  const pgHost = process.env.PGHOST?.toLowerCase();
  if (!pgHost) {
    throw new Error('PGHOST is required to discover the Lakebase instance');
  }
  if (
    cachedInstance?.workspaceHost === host &&
    cachedInstance.pgHost === pgHost
  ) {
    return cachedInstance.name;
  }
  // Database bindings expose a host, so discovery may be needed for existing apps.
  let pageToken = '';
  do {
    const query = new URLSearchParams({ page_size: '100' });
    if (pageToken) query.set('page_token', pageToken);
    const response = await fetch(
      `${host}/api/2.0/database/instances?${query}`,
      { headers },
    );
    if (!response.ok) {
      throw new Error(
        `Failed to resolve Lakebase instance: ${response.status}`,
      );
    }
    const page = (await response.json()) as {
      database_instances?: {
        name: string;
        read_write_dns?: string;
        read_only_dns?: string;
      }[];
      next_page_token?: string;
    };
    const instance = page.database_instances?.find(
      (candidate) =>
        candidate.read_write_dns?.toLowerCase() === pgHost ||
        candidate.read_only_dns?.toLowerCase() === pgHost,
    );
    if (instance?.name) {
      cachedInstance = { workspaceHost: host, pgHost, name: instance.name };
      return instance.name;
    }
    pageToken = page.next_page_token || '';
  } while (pageToken);
  return null;
}

async function generateLakebaseToken(): Promise<string> {
  // CLI auth discovers the workspace host from the selected profile.
  if (getAuthMethod() === 'cli') {
    await getDatabricksUserIdentity(!getCachedCliHost());
  }
  const cachedHost = getAuthMethod() === 'cli' ? getCachedCliHost() : null;
  const host = (cachedHost || getHostUrl()).replace(/\/$/, '');
  const workspaceToken = await getDatabricksToken();
  const headers: Record<string, string> = {
    Authorization: `Bearer ${workspaceToken}`,
    'Content-Type': 'application/json',
  };
  const workspaceId =
    process.env.DATABRICKS_WORKSPACE_ID || getCachedCliWorkspaceId();
  if (workspaceId) {
    headers['X-Databricks-Workspace-Id'] = workspaceId;
  }
  let instanceName: string | null;
  try {
    instanceName = await getLakebaseInstanceName(host, headers);
  } catch (error) {
    if (process.env.LAKEBASE_INSTANCE_NAME || !process.env.PGHOST) {
      throw error;
    }
    instanceName = null;
  }
  if (!instanceName) {
    // Bound app principals may connect to an instance without being able to list it.
    if (!warnedAboutWorkspaceFallback) {
      console.warn(
        '[Lakebase] Cannot resolve the instance from PGHOST. Using workspace OAuth for compatibility. Set LAKEBASE_INSTANCE_NAME to the Provisioned instance name to use database credentials.',
      );
      warnedAboutWorkspaceFallback = true;
    }
    // Retry discovery on refresh, rather than requiring an app restart to recover.
    cachedCredential = {
      token: workspaceToken,
      expiresAt: Date.now() + 5 * 60_000,
      workspaceFallback: true,
    };
    return workspaceToken;
  }
  const response = await fetch(`${host}/api/2.0/database/credentials`, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      request_id: randomUUID(),
      instance_names: [instanceName],
    }),
  });
  if (!response.ok) {
    throw new Error(
      `Failed to generate Lakebase credential: ${response.status}`,
    );
  }

  const credential = (await response.json()) as {
    token?: string;
    expiration_time?: string;
  };
  const parsedExpiration = Date.parse(credential.expiration_time || '');
  // Older API versions may omit expiry or return a format Date.parse cannot read.
  // Use a short cache lifetime, while still rejecting explicitly expired credentials.
  const expiresAt = Number.isFinite(parsedExpiration)
    ? parsedExpiration
    : Date.now() + 5 * 60_000;
  if (!credential.token || expiresAt <= Date.now()) {
    throw new Error('Lakebase returned an invalid or expired credential');
  }
  cachedCredential = { token: credential.token, expiresAt };
  return credential.token;
}

export async function getLakebaseToken(): Promise<string> {
  if (cachedCredential && Date.now() < cachedCredential.expiresAt - 60_000) {
    // The workspace token may expire before discovery is due to be retried.
    if (cachedCredential.workspaceFallback) return getDatabricksToken();
    return cachedCredential.token;
  }
  // Concurrent queries share one refresh instead of minting competing credentials.
  if (!credentialRequest) {
    credentialRequest = generateLakebaseToken().finally(() => {
      credentialRequest = null;
    });
  }
  return credentialRequest;
}
