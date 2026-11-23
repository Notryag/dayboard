import { spawnSync } from "node:child_process";

const result = spawnSync(process.execPath, [
  "node_modules/openapi-typescript/bin/cli.js",
  process.env.OPENAPI_URL || "http://localhost:8000/openapi.json",
  "-o", "src/lib/api/schema.d.ts",
  ...process.argv.slice(2),
], { stdio: "inherit" });
if (result.error) throw result.error;
process.exit(result.status ?? 1);
