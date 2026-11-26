import { afterEach, describe, expect, it, vi } from "vitest";
import { registry } from "./registry.ts";

const ENDPOINT = "https://argus.example/api/registry";
const DIGEST = `sha256:${"a".repeat(64)}`;
const MANIFEST = "application/vnd.oci.image.manifest.v1+json";

afterEach(() => vi.unstubAllGlobals());

describe("the Argus image endpoint", () => {
  it("answers registry pings and rejects uploads and invalid references without contacting GHCR", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const ping = await registry(new Request(ENDPOINT));
    expect(ping.status).toBe(200);
    expect(ping.headers.get("Docker-Distribution-Api-Version")).toBe("registry/2.0");
    const upload = await registry(new Request(ENDPOINT, { method: "PUT" }));
    expect(upload.status).toBe(405);
    const invalid = await registry(new Request(`${ENDPOINT}?resource=manifests&ref=../other`), "argus-owner");
    expect(invalid.status).toBe(404);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("serves the original manifest bytes and digest using anonymous registry access", async () => {
    const manifest = '{"schemaVersion":2}';
    const fetch = vi.fn()
      .mockResolvedValueOnce(Response.json({ token: "anonymous-test-token" }))
      .mockResolvedValueOnce(new Response(manifest, { headers: {
        "Content-Type": MANIFEST, "Content-Length": String(manifest.length), "Docker-Content-Digest": DIGEST,
      } }));
    vi.stubGlobal("fetch", fetch);
    const response = await registry(new Request(`${ENDPOINT}?resource=manifests&ref=0.1.0`, {
      headers: { Accept: MANIFEST, Authorization: "Bearer incoming-token" },
    }), "argus-owner");
    expect(response.status).toBe(200);
    expect(await response.text()).toBe(manifest);
    expect(response.headers.get("Docker-Content-Digest")).toBe(DIGEST);
    expect(fetch.mock.calls[0]?.[0].searchParams.get("scope")).toBe("repository:argus-owner/argus-agent:pull");
    expect(fetch.mock.calls[1]?.[1].headers.get("Authorization")).toBe("Bearer anonymous-test-token");
    expect(fetch.mock.calls[1]?.[1].headers.get("Accept")).toBe(MANIFEST);
  });

  it("returns GHCR's signed blob redirect and blocks a different upstream host", async () => {
    const redirect = "https://pkg-containers.githubusercontent.com/blob?test-signature=1";
    const fetch = vi.fn()
      .mockResolvedValueOnce(Response.json({ token: "anonymous-test-token" }))
      .mockResolvedValueOnce(Response.redirect(redirect, 307))
      .mockResolvedValueOnce(Response.json({ token: "anonymous-test-token" }))
      .mockResolvedValueOnce(Response.redirect("https://unrelated.example/blob", 307));
    vi.stubGlobal("fetch", fetch);
    const request = new Request(`${ENDPOINT}?resource=blobs&ref=${DIGEST}`, { headers: { Range: "bytes=16-" } });
    const response = await registry(request, "argus-owner");
    expect(response.status).toBe(307);
    expect(response.headers.get("Location")).toBe(redirect);
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(fetch.mock.calls[1]?.[1].headers.get("Range")).toBe("bytes=16-");
    expect((await registry(request, "argus-owner")).status).toBe(502);
  });
});
