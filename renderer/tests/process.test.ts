import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { ChildProcessTimeoutError, runChildWithTimeout } from "../src/lib/process.ts";

function isPidAlive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

test("runChildWithTimeout resolves on fast child and kills entire process tree on timeout", async () => {
  const ok = await runChildWithTimeout(process.execPath, ["-e", "process.stdout.write('ok')"], {
    cwd: process.cwd(),
    timeoutMs: 5000,
  });
  assert.equal(ok.exitCode, 0);
  assert.equal(ok.stdout, "ok");

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "storytoon-proc-"));
  const pidFile = path.join(tmpDir, "grandchild.pid");
  const script = `
    const { spawn } = require("node:child_process");
    const fs = require("node:fs");
    const child = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], { stdio: "ignore" });
    fs.writeFileSync(${JSON.stringify(pidFile)}, String(child.pid), "utf-8");
    setInterval(() => {}, 1000);
  `;

  try {
    await assert.rejects(
      () =>
        runChildWithTimeout(process.execPath, ["-e", script], {
          cwd: process.cwd(),
          timeoutMs: 400,
        }),
      ChildProcessTimeoutError,
    );

    const grandchildPid = Number(fs.readFileSync(pidFile, "utf-8").trim());
    assert.ok(Number.isInteger(grandchildPid) && grandchildPid > 0);
    // Allow OS a brief moment to reap killed processes.
    await new Promise((r) => setTimeout(r, 150));
    assert.equal(isPidAlive(grandchildPid), false);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
