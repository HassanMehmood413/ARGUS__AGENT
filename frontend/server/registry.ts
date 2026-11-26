const GHCR = "https://ghcr.io";
const DIGEST = /^sha256:[a-f0-9]{64}$/;
const TAG = /^[a-z0-9_][a-z0-9._-]{0,127}$/i;
const OWNER = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const ACCEPT = [
  "application/vnd.oci.image.index.v1+json",
  "application/vnd.oci.image.manifest.v1+json",
  "application/vnd.docker.distribution.manifest.list.v2+json",
  "application/vnd.docker.distribution.manifest.v2+json",
].join(", ");
const BLOB_HOST = "pkg-containers.githubusercontent.com";

export async function registry(request: Request, owner?: string): Promise<Response> {
  const headers = new Headers({ "Docker-Distribution-Api-Version": "registry/2.0" });
  if (request.method !== "GET" && request.method !== "HEAD") {
    headers.set("Allow", "GET, HEAD");
    return new Response(null, { status: 405, headers });
  }

  const query = new URL(request.url).searchParams;
  const resource = query.get("resource");
  const ref = query.get("ref") ?? "";
  if (resource === null && !ref) return new Response(null, { headers });
  const digest = DIGEST.test(ref);
  const manifest = resource === "manifests" && (digest || TAG.test(ref));
  const blob = resource === "blobs" && digest;
  if (!manifest && !blob) return new Response(null, { status: 404, headers });
  const namespace = owner?.trim();
  if (!namespace || !OWNER.test(namespace)) return new Response(null, { status: 503, headers });

  const image = `${namespace}/argus-agent`;
  const signal = AbortSignal.timeout(12_000);
  try {
    // Fetch an anonymous, read-only token. The website never needs a registry credential.
    const tokenUrl = new URL("/token", GHCR);
    tokenUrl.search = new URLSearchParams({ service: "ghcr.io", scope: `repository:${image}:pull` }).toString();
    const grant = await fetch(tokenUrl, { signal, redirect: "error" });
    if (!grant.ok) return new Response(null, { status: 502, headers });
    const { token } = await grant.json() as { token?: string };
    if (!token) return new Response(null, { status: 502, headers });

    const upstreamHeaders = new Headers({ Authorization: `Bearer ${token}`, "Accept-Encoding": "identity" });
    if (manifest) upstreamHeaders.set("Accept", request.headers.get("Accept") || ACCEPT);
    const range = request.headers.get("Range");
    if (blob && range) upstreamHeaders.set("Range", range);
    const upstream = await fetch(`${GHCR}/v2/${image}/${resource}/${ref}`, {
      method: request.method, headers: upstreamHeaders, redirect: "manual", signal,
    });

    // Container layers download directly from GitHub's blob service.
    const location = upstream.headers.get("Location");
    if (blob && upstream.status === 307 && location) {
      const redirect = new URL(location);
      if (redirect.origin === `https://${BLOB_HOST}` && !redirect.username && !redirect.password) {
        headers.set("Location", redirect.href);
        headers.set("Cache-Control", "no-store");
        return new Response(null, { status: 307, headers });
      }
    }
    if (!upstream.ok) return new Response(null, { status: upstream.status === 404 ? 404 : 502, headers });

    for (const name of ["Content-Type", "Content-Length", "Docker-Content-Digest", "Content-Range", "Accept-Ranges"]) {
      const value = upstream.headers.get(name);
      if (value !== null) headers.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers });
  } catch {
    return new Response(null, { status: 502, headers });
  }
}
