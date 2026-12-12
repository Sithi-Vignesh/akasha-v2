import { createAuthClient } from "@neon/auth";
import { BetterAuthReactAdapter } from "@neon/auth/react";

const neonAuthUrl = import.meta.env.VITE_NEON_AUTH_URL;
if (!neonAuthUrl) {
  throw new Error(
    "Missing VITE_NEON_AUTH_URL environment variable. Set it in frontend/.env.local.",
  );
}

export const authClient = createAuthClient(neonAuthUrl, {
  adapter: BetterAuthReactAdapter({
    fetchOptions: {
      credentials: "include",
    },
  }),
});
