import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(frontendDir, "..");
const openapiPath = path.join(repoRoot, "docs", "openapi.json");
const schemaPath = path.join(frontendDir, "src", "lib", "api", "schema.d.ts");

if (!fs.existsSync(openapiPath)) {
  console.error(`Missing ${openapiPath}. Run backend export_openapi.py first.`);
  process.exit(1);
}
if (!fs.existsSync(schemaPath)) {
  console.error(`Missing ${schemaPath}. Run 'npm run openapi:generate' inside frontend/.`);
  process.exit(1);
}

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-openapi-check-"));
const tmpOut = path.join(tmpDir, "schema.d.ts");
try {
  const cliJs = path.join(frontendDir, "node_modules", "openapi-typescript", "bin", "cli.js");
  execFileSync(process.execPath, [cliJs, openapiPath, "-o", tmpOut], {
    cwd: frontendDir,
    stdio: "pipe",
    windowsHide: true,
  });
  const expected = fs.readFileSync(tmpOut, "utf-8").replace(/\r\n/g, "\n");
  const actual = fs.readFileSync(schemaPath, "utf-8").replace(/\r\n/g, "\n");
  if (actual !== expected) {
    console.error(
      "OpenAPI client types in frontend/src/lib/api/schema.d.ts have drifted from docs/openapi.json. " +
        "Run 'npm run openapi:generate' inside frontend/.",
    );
    process.exit(1);
  }
  console.log("OpenAPI TypeScript client schema is in sync with docs/openapi.json.");
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
