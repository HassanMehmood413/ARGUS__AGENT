import { clusters } from "../../server/clusters.ts";

export default { fetch: (request: Request) => clusters(request, process.env) };
