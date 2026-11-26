import { workspace } from "../../server/workspace.ts";

export default {
  fetch(request: Request) {
    return workspace(request, process.env);
  },
};
