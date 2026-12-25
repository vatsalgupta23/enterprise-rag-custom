/**
 * Loaded before the web server. States each caller's real address in X-Forwarded-For, which the
 * service uses to limit sign-in attempts. Next.js would pass on whatever the caller claims.
 *
 * Behind a proxy of your own that sets this header, start with TRUST_PROXY_HEADERS=true.
 */
import { subscribe } from "node:diagnostics_channel";

if (process.env.TRUST_PROXY_HEADERS !== "true") {
  subscribe("http.server.request.start", ({ request }) => {
    request.headers["x-forwarded-for"] = request.socket.remoteAddress;
  });
}
