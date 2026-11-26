import { createClerkClient } from "@clerk/backend";

interface ClerkEnvironment {
  VITE_CLERK_PUBLISHABLE_KEY?: string;
  CLERK_SECRET_KEY?: string;
  ARGUS_APP_ORIGIN?: string;
}

function sessionResponse(body: { userId: string } | { error: string }, status: number) {
  return Response.json(body, { status, headers: { "Cache-Control": "private, no-store" } });
}

/** Verify the hosted customer's session before any account data is requested. */
export async function verifyClerkSession(request: Request, environment: ClerkEnvironment): Promise<{ userId: string } | Response> {
  const publishableKey = environment.VITE_CLERK_PUBLISHABLE_KEY?.trim();
  const secretKey = environment.CLERK_SECRET_KEY?.trim();
  const origin = environment.ARGUS_APP_ORIGIN?.trim().replace(/\/$/, "");
  if (!publishableKey || !secretKey || !origin) {
    return sessionResponse({ error: "Argus sign-in is not configured." }, 503);
  }
  if (!request.headers.get("authorization")?.startsWith("Bearer ")) {
    return sessionResponse({ error: "Sign in to Argus to continue." }, 401);
  }

  try {
    const clerk = createClerkClient({ publishableKey, secretKey });
    const session = await clerk.authenticateRequest(request, { authorizedParties: [origin] });
    if (session.isAuthenticated) {
      const { userId, sessionId, sessionClaims } = session.toAuth();
      if (userId && sessionId && sessionClaims.azp === origin) {
        return { userId };
      }
    }
  } catch {
    return sessionResponse({ error: "Argus could not verify the session. Try again." }, 503);
  }
  return sessionResponse({ error: "Sign in again to continue." }, 401);
}

export async function clerkSession(request: Request, environment: ClerkEnvironment): Promise<Response> {
  if (request.method !== "GET") {
    return new Response(null, { status: 405, headers: { Allow: "GET" } });
  }
  const session = await verifyClerkSession(request, environment);
  return session instanceof Response ? session : sessionResponse(session, 200);
}
