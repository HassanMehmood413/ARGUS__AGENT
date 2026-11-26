import { syncCluster } from "../../server/clusters.ts";

export default { fetch: (request: Request) => syncCluster(request, process.env) };
