// `npx craftbot`: install CraftBot when it is missing, then hand every
// command to the installed craftbot.py.
//
// Nothing is installed by this package itself. A missing CraftBot is set up
// by the release's own installer (launcher/), run without a window
// (`--headless install`): the same pipeline as the setup window, with its
// pinned Python and verified downloads. The installer is fetched from this
// version's GitHub release and checked against checksums.json, which the
// publish workflow (.github/workflows/npm.yml) writes from those assets.

import { spawn, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { createWriteStream, existsSync, readFileSync } from "node:fs";
import { chmod, mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath, pathToFileURL } from "node:url";

const PACKAGE_DIR = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const RELEASES = "https://github.com/CraftOS-dev/CraftBot/releases";

/** Commands that set CraftBot up first when it is not installed. */
const INSTALLS_FIRST = new Set([undefined, "open", "start", "install", "acp"]);

export function packageVersion() {
  return JSON.parse(readFileSync(path.join(PACKAGE_DIR, "package.json"), "utf8")).version;
}

export function loadChecksums() {
  try {
    return JSON.parse(readFileSync(path.join(PACKAGE_DIR, "checksums.json"), "utf8"));
  } catch {
    return null;
  }
}

/** The data root, as launcher/src/paths.rs (user_data_root) resolves it. */
export function dataRoot(env = process.env, platform = process.platform, home = os.homedir()) {
  const p = platform === "win32" ? path.win32 : path.posix;
  const override = homeOverride(env, platform, home);
  if (override) return override;
  if (platform === "win32") {
    return p.join(env.LOCALAPPDATA || p.join(home, "AppData", "Local"), "CraftBot");
  }
  if (platform === "darwin") {
    return p.join(home, "Library", "Application Support", "CraftBot");
  }
  return p.join(env.XDG_DATA_HOME || p.join(home, ".local", "share"), "craftbot");
}

/** CRAFTBOT_HOME made absolute, as paths.rs (home_override) does. */
export function homeOverride(env = process.env, platform = process.platform, home = os.homedir()) {
  const p = platform === "win32" ? path.win32 : path.posix;
  const raw = (env.CRAFTBOT_HOME || "").trim();
  if (!raw) return null;
  const expanded = raw.startsWith("~") ? p.join(home, raw.slice(1).replace(/^[/\\]+/, "")) : raw;
  return p.resolve(expanded);
}

/** What the installer recorded (launcher.json), when it still holds. */
export function readRecord(root = dataRoot()) {
  let record;
  try {
    record = JSON.parse(readFileSync(path.join(root, "launcher.json"), "utf8"));
  } catch {
    return null;
  }
  const dir = record?.install_dir;
  const python = record?.python;
  if (!dir || !python) return null;
  if (!existsSync(path.join(dir, "craftbot.py")) || !existsSync(python)) return null;
  return { dir, python, version: record.version || "" };
}

/** The release asset holding this computer's installer, or null. */
export function installerAsset(platform = process.platform, arch = process.arch) {
  if (platform === "darwin") return "CraftBotInstaller-macos.zip"; // universal
  // x64 runs on ARM64 Windows through its emulation.
  if (platform === "win32" && (arch === "x64" || arch === "arm64")) {
    return "CraftBotInstaller-windows.exe";
  }
  if (platform === "linux" && arch === "x64") return "CraftBotInstaller-linux-x86_64";
  if (platform === "linux" && arch === "arm64") return "CraftBotInstaller-linux-aarch64";
  return null;
}

/** -1, 0 or 1 for two x.y.z versions; null when either is not one. */
export function compareVersions(a, b) {
  const parse = (v) => {
    const m = /^v?(\d+)\.(\d+)\.(\d+)/.exec(v || "");
    return m ? m.slice(1).map(Number) : null;
  };
  const x = parse(a);
  const y = parse(b);
  if (!x || !y) return null;
  for (let i = 0; i < 3; i++) {
    if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
  }
  return 0;
}

/** The environment craftbot.py runs in, as launcher/src/craftbot.rs sets it. */
export function childEnv(python, env = process.env) {
  const stripped = new Set([
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "PYTHONEXECUTABLE",
    "PYTHONUSERBASE",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
  ]);
  const pipKept = new Set(["PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_TRUSTED_HOST", "PIP_CERT"]);
  const out = {};
  for (const [name, value] of Object.entries(env)) {
    const upper = name.toUpperCase();
    if (stripped.has(upper) || (upper.startsWith("PIP_") && !pipKept.has(upper))) continue;
    out[name] = value;
  }
  Object.assign(out, {
    PYTHONNOUSERSITE: "1",
    PYTHONUTF8: "1",
    PYTHONIOENCODING: "utf-8",
    PIP_DISABLE_PIP_VERSION_CHECK: "1",
    CRAFTBOT_PYTHON: python,
  });
  const home = homeOverride(env);
  if (home) out.CRAFTBOT_HOME = home;
  return out;
}

/** Run a program in this terminal; resolves to its exit code. */
function run(program, args, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(program, args, { stdio: "inherit", ...options });
    // Ctrl+C reaches the child through the terminal; this process waits for
    // it to finish rather than dying first.
    const ignore = () => {};
    process.on("SIGINT", ignore);
    child.on("error", (e) => {
      process.off("SIGINT", ignore);
      reject(e);
    });
    child.on("exit", (code, signal) => {
      process.off("SIGINT", ignore);
      resolve(code ?? (signal ? 1 : 0));
    });
  });
}

/** Download url to file, failing unless its SHA-256 is sha256. */
export async function download(url, file, sha256, { fetchImpl = fetch, log = () => {} } = {}) {
  const response = await fetchImpl(url, { redirect: "follow" });
  if (!response.ok || !response.body) {
    throw new Error(`could not download ${url}: HTTP ${response.status}`);
  }
  const total = Number(response.headers.get("content-length")) || 0;
  const hash = createHash("sha256");
  let read = 0;
  let shown = -1;
  await pipeline(
    Readable.fromWeb(response.body),
    async function* (chunks) {
      for await (const chunk of chunks) {
        hash.update(chunk);
        read += chunk.length;
        const mb = Math.floor(read / 1048576);
        if (mb !== shown) {
          shown = mb;
          log(total ? `${mb} / ${Math.ceil(total / 1048576)} MB` : `${mb} MB`);
        }
        yield chunk;
      }
    },
    createWriteStream(file),
  );
  const actual = hash.digest("hex");
  if (actual !== sha256.toLowerCase()) {
    await rm(file, { force: true });
    throw new Error(`${path.basename(file)} does not match its published checksum (got ${actual}).`);
  }
}

function progress(text) {
  if (process.stderr.isTTY) process.stderr.write(`\r  Downloading CraftBot Setup… ${text}   `);
}

/**
 * Run one installer job (`install`, `repair`) with no window. The installer
 * is this package version's, so it installs that CraftBot version.
 */
export async function runInstaller(
  job,
  version = packageVersion(),
  checksums = loadChecksums(),
  options = {},
) {
  const local = process.env.CRAFTBOT_INSTALLER;
  if (local) return run(local, ["--headless", ...job], options);

  const asset = installerAsset();
  if (!asset) {
    throw new Error(
      `CraftBot has no installer for ${process.platform} ${process.arch}. ` +
        `See ${RELEASES} for other ways to install it.`,
    );
  }
  const sha256 = checksums?.version === version ? checksums.assets?.[asset] : null;
  if (!sha256) {
    throw new Error(
      `This craftbot package (${version}) carries no checksum for ${asset}, so it will not ` +
        `download it. Install a published version (npx craftbot@latest), or set ` +
        `CRAFTBOT_INSTALLER to an installer you downloaded from ${RELEASES}.`,
    );
  }

  const tmp = await mkdtemp(path.join(os.tmpdir(), "craftbot-"));
  try {
    const file = path.join(tmp, asset);
    await download(`${RELEASES}/download/v${version}/${asset}`, file, sha256, { log: progress });
    if (process.stderr.isTTY) process.stderr.write("\n");
    let exe = file;
    if (asset.endsWith(".zip")) {
      execFileSync("ditto", ["-x", "-k", file, tmp]);
      exe = path.join(tmp, "CraftBotInstaller.app", "Contents", "MacOS", "CraftBotInstaller");
    }
    if (process.platform !== "win32") await chmod(exe, 0o755);
    return await run(exe, ["--headless", ...job], options);
  } finally {
    await rm(tmp, { recursive: true, force: true });
  }
}

function runCraftbot(record, args) {
  return run(record.python, [path.join(record.dir, "craftbot.py"), ...args], {
    cwd: record.dir,
    env: childEnv(record.python),
  });
}

/** The bridge inside a folder that holds one (app/ui_layer/acp), or null. */
function bridgeIn(folder) {
  const file = path.join(folder, "serve.mjs");
  return existsSync(file) ? file : null;
}

/** How the bridge runs CraftBot's commands. */
function launcherOf(record) {
  return {
    program: record.python,
    args: [path.join(record.dir, "craftbot.py")],
    cwd: record.dir,
    env: childEnv(record.python),
  };
}

const TOO_OLD = "This CraftBot is too old to work in other apps. Its setup updates it.";

/**
 * `craftbot acp`: CraftBot as an agent in another app, which talks to this
 * program over stdin and stdout. Answers the app also when CraftBot is not
 * installed, and then offers to set it up.
 *
 * The installed CraftBot's own bridge is used when it has one, so the two
 * always match; this package's copy serves until then.
 */
async function serveApp(version) {
  const record = readRecord();
  const installed = record && bridgeIn(path.join(record.dir, "app", "ui_layer", "acp"));
  // In a source checkout the package has no copy of its own (stamp.mjs).
  const own =
    bridgeIn(path.join(PACKAGE_DIR, "acp")) ??
    bridgeIn(path.join(path.dirname(PACKAGE_DIR), "app", "ui_layer", "acp"));
  const { serve } = await import(pathToFileURL(installed ?? own).href);
  await serve({
    stateDir: dataRoot(),
    launcher: installed ? launcherOf(record) : null,
    missing: record ? TOO_OLD : undefined,
    version: record?.version || version,
    async install() {
      // Nothing it prints may reach the app.
      const quiet = { stdio: "ignore", windowsHide: true };
      const code = await runInstaller([record ? "repair" : "install"], version, loadChecksums(), quiet);
      const now = readRecord();
      if (code !== 0 || !now) {
        throw new Error(`CraftBot could not be installed. See ${path.join(dataRoot(), "launcher.log")}`);
      }
      return launcherOf(now);
    },
  });
  return 0;
}

/** `--folder` is meant from where the user is; CraftBot runs elsewhere. */
export function withFullFolder(args, cwd = process.cwd()) {
  // cmd and Windows PowerShell pass "~" on as it is.
  const resolve = (folder) => path.resolve(cwd, folder.replace(/^~(?=$|[\\/])/, () => os.homedir()));
  const full = [...args];
  for (let i = 0; i < full.length; i++) {
    if (full[i] === "--folder" && full[i + 1]) full[i + 1] = resolve(full[i + 1]);
    else if (full[i].startsWith("--folder=")) full[i] = `--folder=${resolve(full[i].slice(9))}`;
  }
  return full;
}

function usage(version) {
  return `craftbot ${version}: install and run CraftBot

  npx craftbot              install CraftBot if needed, start it and open it
  npx craftbot update       update CraftBot to this package's version
  npx craftbot uninstall    remove CraftBot (your data and settings stay)
  npx craftbot <command>    run a CraftBot command:
                            start, stop, restart, status, logs, tui, doctor,
                            autostart, repair
  npx craftbot tui --folder .
                            work in a project folder, in this terminal
  npx craftbot acp          run as an agent in another app (the app starts it);
                            acp --setup sets CraftBot up in this terminal

CraftBot opens in its desktop app when that is installed, else in your browser.
More: ${RELEASES}`;
}

export async function main(argv = process.argv.slice(2)) {
  const version = packageVersion();
  const [command, ...rest] = argv;

  if (command === "-h" || command === "--help" || command === "help") {
    console.log(usage(version));
    return 0;
  }
  if (command === "-v" || command === "--version") {
    const record = readRecord();
    console.log(`craftbot ${version}${record ? ` (CraftBot ${record.version} installed)` : ""}`);
    return 0;
  }

  if (command === "acp" && !rest.includes("--setup")) return serveApp(version);

  let record = readRecord();

  if (command === "update") {
    if (!record) {
      console.error("CraftBot is not installed. Run: npx craftbot");
      return 1;
    }
    if (compareVersions(record.version, version) >= 0) {
      console.log(`CraftBot ${record.version} is up to date.`);
      return 0;
    }
    console.log(`Updating CraftBot ${record.version} to ${version}…`);
    return runInstaller(["repair"], version);
  }

  if (command === "uninstall") {
    if (!record) {
      console.error("CraftBot is not installed.");
      return 1;
    }
    // The installer's uninstall: craftbot.py uninstall (the agent, its
    // auto-start, the shortcut), then the program and its Python. The data
    // folder stays.
    return runInstaller(["uninstall"], version);
  }

  if (command === "acp" && record && !bridgeIn(path.join(record.dir, "app", "ui_layer", "acp"))) {
    console.log(`Updating CraftBot ${record.version} to ${version}…`);
    const code = await runInstaller(["repair"], version);
    if (code !== 0) return code;
    record = readRecord();
  }

  if (!record) {
    if (!INSTALLS_FIRST.has(command)) {
      console.error("CraftBot is not installed. Run: npx craftbot");
      return 1;
    }
    console.log(`Installing CraftBot ${version}…`);
    const code = await runInstaller(["install"], version);
    if (code !== 0) return code;
    record = readRecord();
    if (!record) {
      console.error(`The installer finished, but no CraftBot install was recorded in ${dataRoot()}.`);
      return 1;
    }
    // The installer already ran `craftbot.py install`.
    if (command === "install") return 0;
  } else if (command === undefined && compareVersions(record.version, version) === -1) {
    console.error(`CraftBot ${record.version} is installed; ${version} is available: npx craftbot@latest update`);
  }

  return runCraftbot(record, command === undefined ? ["open"] : withFullFolder(argv));
}
