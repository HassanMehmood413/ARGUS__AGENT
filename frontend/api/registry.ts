import { registry } from "../server/registry.ts";

export default { fetch: (request: Request) => registry(request, process.env.ARGUS_REGISTRY_OWNER) };
