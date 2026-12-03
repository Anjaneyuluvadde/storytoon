import { execFileSync, spawn } from "node:child_process";

export class ChildProcessTimeoutError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ChildProcessTimeoutError";
  }
}

export class ChildProcessCancelledError extends Error {
  constructor(message = "Render child process cancelled.") {
    super(message);
    this.name = "ChildProcessCancelledError";
  }
}

export function killProcessTree(pid: number): void {
  if (!Number.isInteger(pid) || pid <= 0) {
    return;
  }
  if (process.platform === "win32") {
    try {
      execFileSync("taskkill", ["/PID", String(pid), "/T", "/F"], {
        stdio: "ignore",
        windowsHide: true,
      });
    } catch {
      // Process already exited.
    }
    return;
  }
  try {
    process.kill(-pid, "SIGKILL");
  } catch {
    try {
      process.kill(pid, "SIGKILL");
    } catch {
      // Process already exited.
    }
  }
}

export interface RunChildOptions {
  readonly cwd: string;
  readonly timeoutMs: number;
  readonly env?: NodeJS.ProcessEnv;
  readonly signal?: AbortSignal;
  readonly onSpawn?: (pid: number) => void;
}

export interface RunChildResult {
  readonly exitCode: number;
  readonly stdout: string;
  readonly stderr: string;
}

export function runChildWithTimeout(
  command: string,
  args: readonly string[],
  options: RunChildOptions,
): Promise<RunChildResult> {
  if (options.signal?.aborted) {
    return Promise.reject(new ChildProcessCancelledError());
  }

  return new Promise((resolve, reject) => {
    const child = spawn(command, [...args], {
      cwd: options.cwd,
      env: options.env ?? process.env,
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
    });

    if (child.pid !== undefined && options.onSpawn) {
      options.onSpawn(child.pid);
    }

    const stdoutChunks: Buffer[] = [];
    const stderrChunks: Buffer[] = [];
    let settled = false;

    const cleanupSignal = () => {
      if (options.signal) {
        options.signal.removeEventListener("abort", onAbort);
      }
    };

    const onAbort = () => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timer);
      cleanupSignal();
      if (child.pid !== undefined) {
        killProcessTree(child.pid);
      }
      reject(new ChildProcessCancelledError());
    };

    if (options.signal) {
      options.signal.addEventListener("abort", onAbort, { once: true });
    }

    child.stdout?.on("data", (chunk: Buffer) => stdoutChunks.push(chunk));
    child.stderr?.on("data", (chunk: Buffer) => stderrChunks.push(chunk));

    const timer = setTimeout(
      () => {
        if (settled) {
          return;
        }
        settled = true;
        cleanupSignal();
        if (child.pid !== undefined) {
          killProcessTree(child.pid);
        }
        const stderrText = Buffer.concat(stderrChunks).toString("utf-8").trim();
        reject(
          new ChildProcessTimeoutError(
            `Render child process timed out after ${options.timeoutMs}ms` +
              (stderrText ? `: ${stderrText.slice(-300)}` : "."),
          ),
        );
      },
      Math.max(100, options.timeoutMs),
    );

    child.on("error", (err) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timer);
      cleanupSignal();
      if (child.pid !== undefined) {
        killProcessTree(child.pid);
      }
      reject(err);
    });

    child.on("close", (code) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timer);
      cleanupSignal();
      const stdout = Buffer.concat(stdoutChunks).toString("utf-8");
      const stderr = Buffer.concat(stderrChunks).toString("utf-8");
      if (code !== 0) {
        if (child.pid !== undefined) {
          killProcessTree(child.pid);
        }
        reject(
          new Error(
            `Render worker exited with code ${String(code)}: ${stderr.trim() || stdout.trim()}`,
          ),
        );
        return;
      }
      resolve({ exitCode: code, stdout, stderr });
    });
  });
}
