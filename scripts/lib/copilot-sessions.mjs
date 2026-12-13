#!/usr/bin/env node
// Copilot's native session RPC for clean-agents: in-use checks and exact-ID deletion.
// Usage: node copilot-sessions.mjs <runtime package dir> < {"action": "check"|"delete", "ids": [...]}
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const runtime = process.argv[2];
if (!runtime || !path.isAbsolute(runtime)) {
  console.error("Usage: copilot-sessions.mjs <absolute runtime package dir>");
  process.exit(2);
}
let input = "";
for await (const chunk of process.stdin) input += chunk;
const { action, ids } = JSON.parse(input);
if (!["check", "delete"].includes(action) || !Array.isArray(ids)
    || !ids.every(id => typeof id === "string" && /^[0-9a-f-]{36}$/.test(id))) {
  console.error("Invalid request");
  process.exit(2);
}

const { CopilotClient, RuntimeConnection } = await import(
  pathToFileURL(path.join(runtime, "copilot-sdk/index.js")).href);
const spawn = { path: path.join(runtime, "index.js"), env: process.env };
// Copilot 1.0.114 renamed forStdio and moved the client options; older runtimes keep the first shape.
const client = typeof RuntimeConnection.forSpawnedStdio === "function"
  ? new CopilotClient({ runtime: RuntimeConnection.forSpawnedStdio({ ...spawn, workingDirectory: os.tmpdir() }),
      mode: "coding-agent", github: { useLoggedInUser: false } })
  : new CopilotClient({ connection: RuntimeConnection.forStdio(spawn), workingDirectory: os.tmpdir(),
      useLoggedInUser: false });
const timer = setTimeout(() => { console.error("Copilot runtime timed out"); process.exit(1); }, 600000);
let result;
try {
  await client.start();
  const sessions = client.rpc.sessions;
  if (typeof sessions?.checkInUse !== "function" || typeof sessions?.bulkDelete !== "function") {
    throw new Error("This Copilot runtime lacks sessions.checkInUse or sessions.bulkDelete");
  }
  const inUse = ids.length ? (await sessions.checkInUse({ sessionIds: ids })).inUse : [];
  result = { inUse, freedBytes: {} };
  if (action === "delete") {
    const idle = ids.filter(id => !inUse.includes(id));
    if (idle.length) result.freedBytes = (await sessions.bulkDelete({ sessionIds: idle })).freedBytes ?? {};
  }
} finally {
  await client.stop().catch(() => {});
  clearTimeout(timer);
}
process.stdout.write(JSON.stringify(result) + "\n");
