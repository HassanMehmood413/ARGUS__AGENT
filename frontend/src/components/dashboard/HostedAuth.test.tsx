import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import HostedAuth from "./HostedAuth";

const { useAuth } = vi.hoisted(() => ({ useAuth: vi.fn() }));
vi.mock("@clerk/react", () => ({
  SignIn: () => <p>Clerk sign-in form</p>,
  SignUp: () => <p>Clerk sign-up form</p>,
  UserButton: () => <button type="button">Account</button>,
  useAuth,
}));

function openRoute(path: string) {
  render(<MemoryRouter initialEntries={[path]}><HostedAuth /></MemoryRouter>);
}

afterEach(() => {
  useAuth.mockReset();
  vi.unstubAllGlobals();
});

describe("hosted Clerk account flow", () => {
  it("redirects a signed-out visitor from the workspace to sign-in", async () => {
    useAuth.mockReturnValue({ isLoaded: true, isSignedIn: false });
    openRoute("/dashboard");
    expect(await screen.findByText("Clerk sign-in form")).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Clusters" })).toBeNull();
  });

  it("shows a private workspace after the backend confirms the signed-in user", async () => {
    useAuth.mockReturnValue({ isLoaded: true, isSignedIn: true, userId: "user_test", sessionId: "sess_test", getToken: async () => "test-token" });
    const fetch = vi.fn().mockResolvedValue(Response.json({ userId: "user_test", workspace: { id: "workspace_test" } }));
    vi.stubGlobal("fetch", fetch);
    openRoute("/dashboard");
    expect(await screen.findByRole("heading", { name: "Clusters" })).toBeVisible();
    expect(fetch).toHaveBeenCalledWith("/api/v1/workspace", expect.objectContaining({ method: "PUT", headers: { Authorization: "Bearer test-token" } }));
  });

  it("keeps the workspace closed when the authenticated identity does not match", async () => {
    useAuth.mockReturnValue({ isLoaded: true, isSignedIn: true, userId: "user_test", sessionId: "sess_test", getToken: async () => "test-token" });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ userId: "user_other" })));
    openRoute("/dashboard");
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign out and sign in again");
    expect(screen.queryByRole("heading", { name: "Clusters" })).toBeNull();
  });
});
