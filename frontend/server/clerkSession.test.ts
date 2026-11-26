import { beforeEach, describe, expect, it, vi } from "vitest";

import { clerkSession } from "./clerkSession";

const { authenticateRequest } = vi.hoisted(() => ({ authenticateRequest: vi.fn() }));
vi.mock("@clerk/backend", () => ({ createClerkClient: () => ({ authenticateRequest }) }));

const origin = "https://argus.example.test";
const env = { ARGUS_APP_ORIGIN: origin, VITE_CLERK_PUBLISHABLE_KEY: "test-publishable", CLERK_SECRET_KEY: "test-secret" };

function request(token?: string) {
  return new Request(`${origin}/api/v1/auth/session`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
}

beforeEach(() => authenticateRequest.mockReset());

describe("hosted Clerk session endpoint", () => {
  it("rejects requests without a session or a configured deployment", async () => {
    expect((await clerkSession(request(), env)).status).toBe(401);
    expect((await clerkSession(request("session-token"), {})).status).toBe(503);
    expect(authenticateRequest).not.toHaveBeenCalled();
  });

  it("returns the verified Clerk user ID and prevents session responses from being cached", async () => {
    authenticateRequest.mockResolvedValue({
      isAuthenticated: true,
      toAuth: () => ({ userId: "user_example", sessionId: "sess_example", sessionClaims: { azp: origin } }),
    });
    const bearerRequest = request("session-token");
    const response = await clerkSession(bearerRequest, env);
    expect(authenticateRequest).toHaveBeenCalledWith(bearerRequest, { authorizedParties: [origin] });
    expect(response.status).toBe(200);
    expect(response.headers.get("Cache-Control")).toBe("private, no-store");
    expect(await response.json()).toEqual({ userId: "user_example" });
  });

  it("denies signed-out sessions and tokens issued for another origin", async () => {
    authenticateRequest.mockResolvedValueOnce({ isAuthenticated: false });
    expect((await clerkSession(request("invalid-token"), env)).status).toBe(401);
    authenticateRequest.mockResolvedValueOnce({
      isAuthenticated: true,
      toAuth: () => ({ userId: "user_example", sessionId: "sess_example", sessionClaims: { azp: "https://another.example.test" } }),
    });
    expect((await clerkSession(request("other-origin-token"), env)).status).toBe(401);
  });
});
