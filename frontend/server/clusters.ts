import { createHash, randomBytes } from "node:crypto";

import { verifyClerkSession } from "./clerkSession.ts";
import { hostedDatabase, hostedTransaction, type WorkspaceEnvironment } from "./workspace.ts";

const namespacePattern = /^[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?$/;
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const metadata = 'id, name, namespaces, last_seen_at AS "lastSeenAt"';

function json(body: object, status = 200): Response {
  return Response.json(body, { status, headers: { "Cache-Control": "private, no-store" } });
}

function tokenHash(token: string): string {
  return createHash("sha256").update(token).digest("hex");
}

async function readBody(request: Request, max: number): Promise<Record<string, unknown> | undefined> {
  const reader = request.body?.getReader();
  if (!reader) return undefined;
  const decoder = new TextDecoder();
  let size = 0;
  let body = "";
  try {
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) break;
      size += chunk.value.byteLength;
      if (size > max) {
        await reader.cancel();
        return undefined;
      }
      body += decoder.decode(chunk.value, { stream: true });
    }
    const value = JSON.parse(body + decoder.decode());
    return value && typeof value === "object" && !Array.isArray(value) ? value : undefined;
  } catch {
    return undefined;
  } finally {
    reader.releaseLock();
  }
}

export async function clusters(request: Request, env: WorkspaceEnvironment): Promise<Response> {
  if (!["GET", "POST", "DELETE"].includes(request.method)) {
    return new Response(null, { status: 405, headers: { Allow: "GET, POST, DELETE" } });
  }
  const session = await verifyClerkSession(request, env);
  if (session instanceof Response) return session;
  const { userId } = session;
  const id = new URL(request.url).searchParams.get("id");
  if ((id !== null && !uuid.test(id)) || (request.method === "DELETE" && !id)) {
    return json({ error: "Choose a valid cluster." }, 400);
  }

  try {
    const database = hostedDatabase(env);
    if (!database) return json({ error: "Cloud storage is temporarily unavailable." }, 503);
    if (request.method === "GET") {
      return await hostedTransaction(database, "argus.user_id", userId, async (db) => {
        if (id) {
          const { rows } = await db.query(
            `SELECT ${metadata}, snapshot FROM argus_hosted.clusters WHERE owner_user_id = $1 AND id = $2`, [userId, id],
          );
          return rows[0] ? json({ cluster: rows[0] }) : json({ error: "Cluster not found." }, 404);
        }
        const { rows } = await db.query(
          `SELECT ${metadata} FROM argus_hosted.clusters WHERE owner_user_id = $1 ORDER BY created_at`, [userId],
        );
        return json({ clusters: rows });
      });
    }
    if (request.method === "DELETE") {
      return await hostedTransaction(database, "argus.user_id", userId, async (db) => {
        const { rowCount } = await db.query("DELETE FROM argus_hosted.clusters WHERE owner_user_id = $1 AND id = $2", [userId, id]);
        return rowCount ? new Response(null, { status: 204 }) : json({ error: "Cluster not found." }, 404);
      });
    }
    const input = await readBody(request, 4096);
    const name = typeof input?.name === "string" ? input.name.trim() : "";
    const namespaces = Array.isArray(input?.namespaces) ? [...new Set(input.namespaces)] : [];
    if (!name || name.length > 60 || namespaces.length === 0 || namespaces.length > 20 ||
      namespaces.some((value) => typeof value !== "string" || value === "argus" || !namespacePattern.test(value))) {
      return json({ error: "Enter a cluster name and up to 20 valid app namespaces." }, 400);
    }
    const token = randomBytes(32).toString("base64url");
    return await hostedTransaction(database, "argus.user_id", userId, async (db) => {
      await db.query("SELECT pg_advisory_xact_lock(hashtext($1))", [userId]);
      const { rowCount } = await db.query("SELECT id FROM argus_hosted.clusters WHERE owner_user_id = $1 LIMIT 10", [userId]);
      if ((rowCount ?? 0) >= 10) return json({ error: "This workspace can connect up to 10 clusters." }, 409);
      await db.query("INSERT INTO argus_hosted.workspaces (owner_user_id) VALUES ($1) ON CONFLICT DO NOTHING", [userId]);
      const { rows } = await db.query(
        `INSERT INTO argus_hosted.clusters (owner_user_id, name, namespaces, token_hash) VALUES ($1, $2, $3, $4) RETURNING ${metadata}`,
        [userId, name, namespaces, tokenHash(token)],
      );
      const origin = env.ARGUS_APP_ORIGIN?.trim().replace(/\/$/, "");
      return json({ cluster: rows[0], token, syncUrl: `${origin}/api/v1/cluster-sync` }, 201);
    });
  } catch {
    console.error("Argus could not read or change a hosted cluster.");
    return json({ error: "Cluster storage is temporarily unavailable." }, 503);
  }
}

function validRows(value: unknown, limit: number, valid: (row: Record<string, unknown>) => boolean): boolean {
  return Array.isArray(value) && value.length <= limit && value.every((item) => item &&
    typeof item === "object" && !Array.isArray(item) && valid(item));
}

function textFields(row: Record<string, unknown>, fields: string[]): boolean {
  return fields.every((field) => typeof row[field] === "string");
}

export async function syncCluster(request: Request, env: WorkspaceEnvironment): Promise<Response> {
  if (request.method !== "POST") return new Response(null, { status: 405, headers: { Allow: "POST" } });
  const token = /^Bearer ([A-Za-z0-9_-]{43})$/.exec(request.headers.get("authorization") ?? "")?.[1];
  if (!token) return json({ error: "Cluster credentials are required." }, 401);
  const body = await readBody(request, 384 * 1024);
  if (!body || typeof body.dryRun !== "boolean" ||
    !validRows(body.apps, 400, (row) => textFields(row, ["name", "namespace", "state", "detail"]) &&
      Number.isSafeInteger(row.replicas) && Number.isSafeInteger(row.readyReplicas)) ||
    !validRows(body.incidents, 50, (row) => textFields(row, ["id", "name", "namespace", "status", "createdAt", "updatedAt"]) &&
      typeof row.verified === "boolean" && ["decision", "decisionSource", "cause", "action", "report"].every(
        (field) => row[field] === null || typeof row[field] === "string",
      )) ||
    !validRows(body.problems, 20, (row) => textFields(row, ["namespace", "message"]))) {
    return json({ error: "The cluster snapshot was invalid or too large." }, 400);
  }
  try {
    const database = hostedDatabase(env);
    if (!database) return json({ error: "Cloud storage is temporarily unavailable." }, 503);
    const hash = tokenHash(token);
    const snapshot = { apps: body.apps, incidents: body.incidents, problems: body.problems, dryRun: body.dryRun };
    return await hostedTransaction(database, "argus.cluster_token_hash", hash, async (db) => {
      const result = await db.query(
        "UPDATE argus_hosted.clusters SET snapshot = $1, last_seen_at = now() WHERE token_hash = $2",
        [JSON.stringify(snapshot), hash],
      );
      return result.rowCount ? new Response(null, { status: 204 }) : json({ error: "Cluster credentials are invalid." }, 401);
    });
  } catch {
    console.error("Argus could not store a cluster snapshot.");
    return json({ error: "Cluster storage is temporarily unavailable." }, 503);
  }
}
