/**
 * Portal-internal pi extension overriding pi's built-in file and shell tools
 * (`bash`, `read`, `write`, `edit`, `ls`, `grep`, `find`) to execute as the
 * agent's dedicated unprivileged Linux user (`pi-agent-<hash>`) via `setpriv`
 * with a scrubbed environment.
 *
 * Loaded only when the OS sandbox is enabled on a supported Linux host.
 */

import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { pathToFileURL } from "node:url";

const KEEP_ENV = new Set([
  "PATH",
  "LANG",
  "LANGUAGE",
  "LC_ALL",
  "LC_CTYPE",
  "TERM",
  "TZ",
  "COLUMNS",
  "LINES",
  "NO_COLOR",
  "FORCE_COLOR",
  "PYTHAGORAS_AGENT",
  "PYTHAGORAS_AGENT_ID",
]);

const PICTURE_TYPES = new Set([
  "image/jpeg",
  "image/png",
  "image/gif",
  "image/webp",
  "image/bmp",
]);

function parseWho() {
  const raw = process.env.PYTHAGORAS_SANDBOX_WHO || "";
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (
      parsed &&
      typeof parsed.user === "string" &&
      Number.isInteger(parsed.uid) &&
      Number.isInteger(parsed.gid) &&
      Number.isInteger(parsed.shared) &&
      typeof parsed.home === "string" &&
      typeof parsed.tmp === "string"
    ) {
      return parsed;
    }
  } catch {
    return null;
  }
  return null;
}

function asAgent(who) {
  return [
    "setpriv",
    `--reuid=${who.uid}`,
    `--regid=${who.gid}`,
    `--groups=${who.gid},${who.shared}`,
    "--inh-caps=-all",
    "--",
  ];
}

function sandboxEnv(base, who) {
  const out = {};
  for (const [key, value] of Object.entries(base || {})) {
    if (value === undefined) continue;
    if (
      KEEP_ENV.has(key) ||
      (key.startsWith("PI_") &&
        key !== "PI_CODING_AGENT_DIR" &&
        !/KEY|TOKEN|SECRET|PASSWORD/i.test(key))
    ) {
      out[key] = value;
    }
  }
  const shell = existsSync("/bin/bash") ? "/bin/bash" : "/bin/sh";
  out.HOME = who.home;
  out.USER = who.user;
  out.LOGNAME = who.user;
  out.SHELL = shell;
  out.TMPDIR = who.tmp;
  if (!out.GIT_CONFIG_COUNT) {
    out.GIT_CONFIG_COUNT = "1";
    out.GIT_CONFIG_KEY_0 = "safe.directory";
    out.GIT_CONFIG_VALUE_0 = "*";
  }
  out.PATH = out.PATH || "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin";
  return out;
}

function shQuote(s) {
  return `'${String(s).replace(/'/g, "'\\''")}'`;
}

function runAsAgent(who, argv, input, options = {}) {
  return new Promise((resolve, reject) => {
    const [cmd, ...args] = [...asAgent(who), ...argv];
    const child = spawn(cmd, args, {
      env: sandboxEnv(process.env, who),
      cwd: options.cwd || "/",
      stdio: [input === undefined ? "ignore" : "pipe", "pipe", "pipe"],
    });
    if (options.signal) {
      options.signal.addEventListener("abort", () => child.kill("SIGTERM"), { once: true });
    }
    const out = [];
    let err = "";
    child.stdout.on("data", (d) => out.push(d));
    child.stderr.on("data", (d) => {
      err += d.toString();
    });
    child.on("error", reject);
    child.on("close", (code) => {
      resolve({ code, stdout: Buffer.concat(out), stderr: err.trim() });
    });
    if (child.stdin) {
      child.stdin.on("error", () => {});
      child.stdin.end(input);
    }
  });
}

function fsError(op, target, ran) {
  const denied = /permission denied|operation not permitted/i.test(ran.stderr);
  const missing = /no such file|not a directory/i.test(ran.stderr);
  const code = denied ? "EACCES" : missing ? "ENOENT" : "EIO";
  const why = denied
    ? "the sandbox does not let the agent do that here"
    : ran.stderr || `exit ${ran.code}`;
  const err = new Error(`${op} ${target}: ${why}`);
  err.code = code;
  err.path = target;
  return err;
}

function fileOperations(who) {
  const run = (argv, input) => runAsAgent(who, argv, input);
  const testFlag = async (flag, p) => (await run(["test", flag, p])).code === 0;
  const exists = async (p) => {
    const ran = await run(["stat", "--", p]);
    return ran.code === 0 || /permission denied/i.test(ran.stderr);
  };
  const readFile = async (p) => {
    const ran = await run(["cat", "--", p]);
    if (ran.code !== 0) throw fsError("read", p, ran);
    return ran.stdout;
  };
  const writeFile = async (p, content) => {
    const ran = await run(["sh", "-c", 'umask 002; cat > "$1"', "sh", p], content);
    if (ran.code !== 0) throw fsError("write", p, ran);
  };
  const access = async (p, write = false) => {
    const ran = await run(["head", "-c", "0", "--", p]);
    if (ran.code !== 0) throw fsError("access", p, ran);
    if (write && !(await testFlag("-w", p))) {
      throw fsError("access", p, { code: 1, stdout: Buffer.alloc(0), stderr: "Permission denied" });
    }
  };
  const detectImageMimeType = async (p) => {
    const ran = await run(["file", "--brief", "--mime-type", "--", p]);
    if (ran.code !== 0) return null;
    const type = ran.stdout.toString("utf8").trim();
    return PICTURE_TYPES.has(type) ? type : null;
  };
  return {
    read: { readFile, access: (p) => access(p), detectImageMimeType },
    write: {
      writeFile,
      mkdir: async (dir) => {
        const ran = await run(["sh", "-c", 'umask 002; mkdir -p -- "$1"', "sh", dir]);
        if (ran.code !== 0) throw fsError("mkdir", dir, ran);
      },
    },
    edit: { readFile, writeFile, access: (p) => access(p, true) },
    ls: {
      exists,
      stat: async (p) => {
        const ran = await run(["stat", "-c", "%F", "--", p]);
        if (ran.code !== 0) throw fsError("stat", p, ran);
        const dir = ran.stdout.toString("utf8").trim() === "directory";
        return { isDirectory: () => dir };
      },
      readdir: async (p) => {
        const ran = await run(["ls", "-1A", "--", p]);
        if (ran.code !== 0) throw fsError("list", p, ran);
        return ran.stdout.toString("utf8").split("\n").filter(Boolean);
      },
    },
  };
}

const TOOL_RUNNER = `
let input = "";
for await (const chunk of process.stdin) input += chunk;
const { moduleUrl, tool, cwd, params } = JSON.parse(input);
const pi = await import(moduleUrl);
const make = { grep: pi.createGrepTool, find: pi.createFindTool }[tool];
try {
  const result = await make(cwd).execute("sandbox", params);
  process.stdout.write(JSON.stringify({ result }));
} catch (e) {
  process.stdout.write(JSON.stringify({ error: String(e?.message ?? e) }));
}
`;

async function runToolAsAgent(who, moduleUrl, tool, cwd, params, signal) {
  const ran = await runAsAgent(
    who,
    [process.execPath, "--input-type=module", "-e", TOOL_RUNNER],
    JSON.stringify({ moduleUrl, tool, cwd, params }),
    { cwd, signal },
  );
  let answer;
  try {
    answer = JSON.parse(ran.stdout.toString("utf8"));
  } catch {
    throw new Error(
      `${tool} could not run in the sandbox: ${ran.stderr.split("\n").slice(-3).join(" ") || `exit ${ran.code}`}`,
    );
  }
  if (answer.error) throw new Error(answer.error);
  return answer.result;
}

const WHO = parseWho();
const MODULE_PATH = process.env.PYTHAGORAS_SANDBOX_PI_MODULE || "";
const MODULE_URL = MODULE_PATH ? pathToFileURL(MODULE_PATH).href : "";
const PI_MOD = WHO && MODULE_URL ? await import(MODULE_URL).catch(() => null) : null;

export default function sandboxToolsExtension(pi) {
  if (!WHO || !PI_MOD) return;
  const cwd = process.cwd();
  const ops = fileOperations(WHO);
  const shell = existsSync("/bin/bash") ? "/bin/bash" : "/bin/sh";

  pi.registerTool(
    PI_MOD.createBashToolDefinition(cwd, {
      spawnHook: (context) => ({
        command: `exec ${asAgent(WHO).join(" ")} ${shell} -c ${shQuote(`umask 002\n${context.command}`)}`,
        cwd: context.cwd,
        env: sandboxEnv(context.env, WHO),
      }),
    }),
  );
  pi.registerTool(PI_MOD.createReadToolDefinition(cwd, { operations: ops.read }));
  pi.registerTool(PI_MOD.createWriteToolDefinition(cwd, { operations: ops.write }));
  pi.registerTool(PI_MOD.createEditToolDefinition(cwd, { operations: ops.edit }));
  pi.registerTool(PI_MOD.createLsToolDefinition(cwd, { operations: ops.ls }));

  for (const [name, make] of [
    ["grep", PI_MOD.createGrepToolDefinition],
    ["find", PI_MOD.createFindToolDefinition],
  ]) {
    const def = make(cwd);
    pi.registerTool({
      ...def,
      execute: (_id, params, signal) => runToolAsAgent(WHO, MODULE_URL, name, cwd, params, signal),
    });
  }
}
