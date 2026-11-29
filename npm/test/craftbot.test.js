import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import {
  chmodSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, test } from "node:test";

import {
  childEnv,
  compareVersions,
  dataRoot,
  download,
  installerAsset,
  main,
  readRecord,
} from "../lib/craftbot.js";

describe("dataRoot matches the installer's", () => {
  test("per platform", () => {
    assert.equal(dataRoot({}, "linux", "/home/ada"), "/home/ada/.local/share/craftbot");
    assert.equal(dataRoot({ XDG_DATA_HOME: "/data" }, "linux", "/home/ada"), "/data/craftbot");
    assert.equal(
      dataRoot({}, "darwin", "/Users/ada"),
      "/Users/ada/Library/Application Support/CraftBot",
    );
    assert.equal(
      dataRoot({ LOCALAPPDATA: "C:\\Users\\Ada\\AppData\\Local" }, "win32", "C:\\Users\\Ada"),
      "C:\\Users\\Ada\\AppData\\Local\\CraftBot",
    );
  });

  test("CRAFTBOT_HOME wins, made absolute", () => {
    assert.equal(dataRoot({ CRAFTBOT_HOME: "/srv/cb" }, "linux", "/home/ada"), "/srv/cb");
    assert.equal(dataRoot({ CRAFTBOT_HOME: "~/cb" }, "linux", "/home/ada"), "/home/ada/cb");
    assert.equal(dataRoot({ CRAFTBOT_HOME: "rel" }, "linux", "/home/ada"), path.posix.resolve("rel"));
    assert.equal(dataRoot({ CRAFTBOT_HOME: "  " }, "linux", "/home/ada"), "/home/ada/.local/share/craftbot");
  });
});

test("each computer gets its release asset", () => {
  assert.equal(installerAsset("linux", "x64"), "CraftBotInstaller-linux-x86_64");
  assert.equal(installerAsset("linux", "arm64"), "CraftBotInstaller-linux-aarch64");
  assert.equal(installerAsset("darwin", "arm64"), "CraftBotInstaller-macos.zip");
  assert.equal(installerAsset("darwin", "x64"), "CraftBotInstaller-macos.zip");
  assert.equal(installerAsset("win32", "x64"), "CraftBotInstaller-windows.exe");
  assert.equal(installerAsset("win32", "arm64"), "CraftBotInstaller-windows.exe");
  assert.equal(installerAsset("linux", "ia32"), null);
  assert.equal(installerAsset("freebsd", "x64"), null);
});

test("versions compare numerically", () => {
  assert.equal(compareVersions("1.4.5", "1.4.6"), -1);
  assert.equal(compareVersions("1.10.0", "1.9.9"), 1);
  assert.equal(compareVersions("v1.4.6", "1.4.6"), 0);
  assert.equal(compareVersions("latest", "1.4.6"), null);
});

test("craftbot.py runs isolated from the user's Python setup", () => {
  const env = childEnv("/py/bin/python3", {
    PATH: "/usr/bin",
    PYTHONPATH: "/elsewhere",
    VIRTUAL_ENV: "/venv",
    PIP_REQUIRE_VIRTUALENV: "1",
    PIP_INDEX_URL: "https://mirror.example/simple",
  });
  assert.equal(env.PATH, "/usr/bin");
  assert.equal(env.PYTHONPATH, undefined);
  assert.equal(env.VIRTUAL_ENV, undefined);
  assert.equal(env.PIP_REQUIRE_VIRTUALENV, undefined);
  assert.equal(env.PIP_INDEX_URL, "https://mirror.example/simple");
  assert.equal(env.CRAFTBOT_PYTHON, "/py/bin/python3");
  assert.equal(env.PYTHONNOUSERSITE, "1");
});

describe("downloads", () => {
  let dir;
  beforeEach(() => {
    dir = mkdtempSync(path.join(os.tmpdir(), "craftbot-test-"));
  });
  afterEach(() => rmSync(dir, { recursive: true, force: true }));

  const bytes = Buffer.from("installer bytes");
  const sha = createHash("sha256").update(bytes).digest("hex");
  const fetchImpl = async () => new Response(bytes, { headers: { "content-length": String(bytes.length) } });

  test("keep a file that matches its checksum", async () => {
    const file = path.join(dir, "installer");
    await download("https://example.invalid/i", file, sha, { fetchImpl });
    assert.deepEqual(readFileSync(file), bytes);
  });

  test("delete a file that does not", async () => {
    const file = path.join(dir, "installer");
    await assert.rejects(
      download("https://example.invalid/i", file, "0".repeat(64), { fetchImpl }),
      /does not match its published checksum/,
    );
    assert.equal(existsSync(file), false);
  });

  test("fail on an HTTP error", async () => {
    const missing = async () => new Response("no", { status: 404 });
    await assert.rejects(
      download("https://example.invalid/i", path.join(dir, "x"), sha, { fetchImpl: missing }),
      /HTTP 404/,
    );
  });
});

// An install whose "python" is node and whose craftbot.py records the
// arguments it was given, so main() runs end to end without CraftBot.
describe("main", () => {
  let home;
  let calls;
  let recorder;
  const saved = {};
  const env = ["CRAFTBOT_HOME", "CRAFTBOT_INSTALLER"];

  /** The install record and craftbot.py an installer leaves behind. */
  function install(version) {
    const dir = path.join(home, "source");
    mkdirSync(dir, { recursive: true });
    copyFileSync(recorder, path.join(dir, "craftbot.py"));
    writeFileSync(
      path.join(home, "launcher.json"),
      JSON.stringify({ schema: 2, install_dir: dir, python: process.execPath, version }),
    );
  }

  beforeEach(() => {
    for (const name of env) saved[name] = process.env[name];
    home = mkdtempSync(path.join(os.tmpdir(), "craftbot-home-"));
    calls = path.join(home, "calls.txt");
    recorder = path.join(home, "recorder.cjs");
    writeFileSync(
      recorder,
      `require("fs").appendFileSync(${JSON.stringify(calls)}, process.argv.slice(2).join(" ") + "\\n")\n`,
    );
    process.env.CRAFTBOT_HOME = home;
    delete process.env.CRAFTBOT_INSTALLER;
  });
  afterEach(() => {
    for (const name of env) {
      if (saved[name] === undefined) delete process.env[name];
      else process.env[name] = saved[name];
    }
    rmSync(home, { recursive: true, force: true });
  });

  const recorded = () => (existsSync(calls) ? readFileSync(calls, "utf8").trim().split("\n") : []);

  test("a command needs an install", async () => {
    assert.equal(await main(["status"]), 1);
    assert.deepEqual(recorded(), []);
  });

  test("an installed CraftBot gets the command; none means open", async () => {
    install("1.4.5");
    assert.equal(readRecord(home).version, "1.4.5");
    assert.equal(await main(["status"]), 0);
    assert.equal(await main([]), 0);
    assert.equal(await main(["logs", "-n", "5"]), 0);
    assert.deepEqual(recorded(), ["status", "open", "logs -n 5"]);
  });

  test("a record whose files are gone is no install", async () => {
    install("1.4.5");
    rmSync(path.join(home, "source"), { recursive: true });
    assert.equal(readRecord(home), null);
    writeFileSync(path.join(home, "launcher.json"), "{not json");
    assert.equal(readRecord(home), null);
  });

  // The installer stand-ins are scripts run directly, which Windows cannot.
  const scripts = { skip: process.platform === "win32" && "needs executable scripts" };

  test("a missing CraftBot is installed, then opened", scripts, async () => {
    // The installer stand-in records its job and leaves an install behind.
    const installer = path.join(home, "installer.mjs");
    writeFileSync(
      installer,
      `#!${process.execPath}
import { appendFileSync, copyFileSync, mkdirSync, writeFileSync } from "node:fs";
appendFileSync(${JSON.stringify(calls)}, "installer " + process.argv.slice(2).join(" ") + "\\n");
const dir = ${JSON.stringify(path.join(home, "source"))};
mkdirSync(dir, { recursive: true });
copyFileSync(${JSON.stringify(recorder)}, dir + "/craftbot.py");
writeFileSync(${JSON.stringify(path.join(home, "launcher.json"))},
  JSON.stringify({ install_dir: dir, python: ${JSON.stringify(process.execPath)}, version: "1.4.6" }));
`,
    );
    chmodSync(installer, 0o755);
    process.env.CRAFTBOT_INSTALLER = installer;
    assert.equal(await main([]), 0);
    assert.deepEqual(recorded(), ["installer --headless install", "open"]);
  });

  test("install stops after the installer, which ran craftbot.py install", scripts, async () => {
    const installer = path.join(home, "installer.sh");
    writeFileSync(installer, `#!/bin/sh\necho "installer $*" >> "${calls}"\nexit 3\n`);
    chmodSync(installer, 0o755);
    process.env.CRAFTBOT_INSTALLER = installer;
    assert.equal(await main(["install"]), 3);
    assert.deepEqual(recorded(), ["installer --headless install"]);
  });

  test("uninstall is the installer's", scripts, async () => {
    install("1.4.5");
    const installer = path.join(home, "installer.sh");
    writeFileSync(installer, `#!/bin/sh\necho "installer $*" >> "${calls}"\n`);
    chmodSync(installer, 0o755);
    process.env.CRAFTBOT_INSTALLER = installer;
    assert.equal(await main(["uninstall"]), 0);
    assert.deepEqual(recorded(), ["installer --headless uninstall"]);
  });

  test("update runs the installer's repair only for a newer version", async () => {
    install("99.0.0");
    assert.equal(await main(["update"]), 0);
    assert.deepEqual(recorded(), []);
  });

  test("an unpublished build refuses to download an installer", async () => {
    await assert.rejects(main([]), /carries no checksum/);
  });
});
