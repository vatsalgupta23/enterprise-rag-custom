import { spawn } from "node:child_process";
import { expect, test } from "@playwright/test";

// Sign-in limits depend on this. A small server stands in for the app, since using up the real
// limit would stop the next run from signing in.
const SERVER = `
  const http = require("node:http");
  const server = http.createServer((req, res) => res.end(req.headers["x-forwarded-for"] ?? "none"));
  server.listen(0, "127.0.0.1", () => console.log(String(server.address().port)));
`;

async function addressSeen(env: Record<string, string>) {
  const server = spawn(process.execPath, ["--import", "./client-address.mjs", "-e", SERVER], {
    env: { ...process.env, ...env },
  });
  try {
    const port = await new Promise((resolve, reject) => {
      server.stdout.once("data", (data) => resolve(String(data).trim()));
      server.once("exit", () => reject(new Error("The server did not start.")));
    });
    const reply = await fetch(`http://127.0.0.1:${port}`, {
      headers: { "X-Forwarded-For": "203.0.113.9" },
    });
    return await reply.text();
  } finally {
    server.kill();
  }
}

test("a made-up address is replaced with the real one", async () => {
  expect(await addressSeen({ TRUST_PROXY_HEADERS: "" })).toBe("127.0.0.1");
});

test("a trusted proxy's address is kept", async () => {
  expect(await addressSeen({ TRUST_PROXY_HEADERS: "true" })).toBe("203.0.113.9");
});
