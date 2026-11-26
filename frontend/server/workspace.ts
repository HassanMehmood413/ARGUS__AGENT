import { attachDatabasePool } from "@vercel/functions";
import { Pool, type PoolClient } from "pg";

import { verifyClerkSession } from "./clerkSession.ts";

export type WorkspaceEnvironment = Parameters<typeof verifyClerkSession>[1] & {
  DATABASE_URL?: string;
  ARGUS_DEMO_DATABASE_URL?: string;
};

let pool: Pool | undefined;

export function hostedDatabase(environment: WorkspaceEnvironment): Pool | undefined {
  const connectionString = (environment.VITE_CLERK_PUBLISHABLE_KEY?.startsWith("pk_test_") && process.env.VERCEL === "1"
    ? environment.ARGUS_DEMO_DATABASE_URL
    : environment.DATABASE_URL)?.trim();
  if (!connectionString) return undefined;
  if (!pool) {
    pool = new Pool({ connectionString, max: 5, connectionTimeoutMillis: 10_000 });
    pool.on("error", () => console.error("An idle Argus database connection closed."));
    if (process.env.VERCEL === "1") attachDatabasePool(pool);
  }
  return pool;
}

export async function hostedTransaction<T>(
  database: Pool,
  context: "argus.user_id" | "argus.cluster_token_hash",
  identity: string,
  operation: (client: PoolClient) => Promise<T>,
): Promise<T> {
  const client = await database.connect();
  let destroy = false;
  try {
    await client.query("BEGIN");
    // The tenant context ends with this transaction, even when Neon reuses the connection.
    await client.query(`SELECT set_config('${context}', $1, true)`, [identity]);
    const result = await operation(client);
    await client.query("COMMIT");
    return result;
  } catch (error) {
    await client.query("ROLLBACK").catch(() => { destroy = true; });
    throw error;
  } finally {
    client.release(destroy);
  }
}

export async function openWorkspace(userId: string, database: Pool): Promise<{ id: string; createdAt: string }> {
  return hostedTransaction(database, "argus.user_id", userId, async (client) => {
    await client.query(
      "INSERT INTO argus_hosted.workspaces (owner_user_id) VALUES ($1) ON CONFLICT (owner_user_id) DO NOTHING",
      [userId],
    );
    const { rows } = await client.query<{ id: string; created_at: Date }>(
      "SELECT id, created_at FROM argus_hosted.workspaces WHERE owner_user_id = $1",
      [userId],
    );
    const workspace = rows[0];
    if (!workspace) throw new Error("Workspace was not available after provisioning.");
    return { id: workspace.id, createdAt: workspace.created_at.toISOString() };
  });
}

export async function workspace(request: Request, environment: WorkspaceEnvironment): Promise<Response> {
  if (request.method !== "PUT") {
    return new Response(null, { status: 405, headers: { Allow: "PUT" } });
  }
  const session = await verifyClerkSession(request, environment);
  if (session instanceof Response) return session;

  const headers = { "Cache-Control": "private, no-store" };
  try {
    const database = hostedDatabase(environment);
    if (database) {
      const result = await openWorkspace(session.userId, database);
      return Response.json({ userId: session.userId, workspace: result }, { headers });
    }
  } catch {
    console.error("Argus could not load the hosted workspace from the database.");
  }
  return Response.json({ error: "Your workspace is temporarily unavailable." }, { status: 503, headers });
}
