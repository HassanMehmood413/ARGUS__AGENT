import { beforeEach, describe, expect, it, vi } from "vitest";

import { workspace } from "./workspace";

const { verifySession, connect, query, release } = vi.hoisted(() => ({
  verifySession: vi.fn(), connect: vi.fn(), query: vi.fn(), release: vi.fn(),
}));
vi.mock("./clerkSession.ts", () => ({ verifyClerkSession: verifySession }));
vi.mock("pg", () => ({ Pool: class { connect = connect; on = vi.fn(); } }));

const url = "https://argus.example.test/api/v1/workspace";
const env = { DATABASE_URL: "postgresql://example.invalid/argus_hosted" };

beforeEach(() => {
  vi.clearAllMocks();
  verifySession.mockReset();
  connect.mockResolvedValue({ query, release });
  query.mockReset().mockResolvedValue({ rows: [] });
});

describe("hosted workspace API", () => {
  it("denies unauthenticated users before opening a database connection", async () => {
    verifySession.mockResolvedValue(new Response(null, { status: 401 }));
    const response = await workspace(new Request(url, { method: "PUT" }), env);
    expect(response.status).toBe(401);
    expect(connect).not.toHaveBeenCalled();
  });

  it("sets the database tenant from Clerk and ignores a user ID supplied by the caller", async () => {
    verifySession.mockResolvedValue({ userId: "user_authenticated" });
    query.mockImplementation(async (sql: string) => ({
      rows: sql.startsWith("SELECT id, created_at")
        ? [{ id: "workspace_owned", created_at: new Date("2026-11-26T07:00:00.000Z") }]
        : [],
    }));
    const request = new Request(url, { method: "PUT", body: JSON.stringify({ userId: "user_other" }) });
    const response = await workspace(request, env);

    expect(query).toHaveBeenNthCalledWith(1, "BEGIN");
    expect(query).toHaveBeenNthCalledWith(2, "SELECT set_config('argus.user_id', $1, true)", ["user_authenticated"]);
    expect(query).toHaveBeenNthCalledWith(3, expect.stringContaining("ON CONFLICT"), ["user_authenticated"]);
    expect(query).toHaveBeenNthCalledWith(4, expect.stringContaining("WHERE owner_user_id = $1"), ["user_authenticated"]);
    expect(query).toHaveBeenNthCalledWith(5, "COMMIT");
    expect(release).toHaveBeenCalledWith(false);
    expect(response.headers.get("Cache-Control")).toBe("private, no-store");
    expect(await response.json()).toEqual({
      userId: "user_authenticated",
      workspace: { id: "workspace_owned", createdAt: "2026-11-26T07:00:00.000Z" },
    });
  });
});
