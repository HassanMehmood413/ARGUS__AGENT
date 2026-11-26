import { clerkSession } from "../../../server/clerkSession.ts";

export default {
  fetch(request: Request) {
    return clerkSession(request, {
      VITE_CLERK_PUBLISHABLE_KEY: process.env.VITE_CLERK_PUBLISHABLE_KEY,
      CLERK_SECRET_KEY: process.env.CLERK_SECRET_KEY,
      ARGUS_APP_ORIGIN: process.env.ARGUS_APP_ORIGIN,
    });
  },
};
