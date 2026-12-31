#!/usr/bin/env node
// Prepare the package for one release before `npm publish`:
//
//   node scripts/stamp.mjs v1.4.6 <folder with that release's installers>
//
// Sets the package version to the tag's and writes checksums.json, the
// SHA-256 of every installer the package may download. The package refuses
// to run an installer that does not match. Copies the bridge to other apps
// (app/ui_layer/acp) into acp/: `npx craftbot acp` works before CraftBot is
// installed.

import { createHash } from "node:crypto";
import { cpSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ASSETS = [
  "CraftBotInstaller-linux-x86_64",
  "CraftBotInstaller-linux-aarch64",
  "CraftBotInstaller-macos.zip",
  "CraftBotInstaller-windows.exe",
];

const [tag, folder] = process.argv.slice(2);
const version = /^v(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$/.exec(tag || "")?.[1];
if (!version || !folder) {
  console.error("usage: node scripts/stamp.mjs v<x.y.z> <folder with the release's installers>");
  process.exit(2);
}

const assets = {};
for (const name of ASSETS) {
  const bytes = readFileSync(path.join(folder, name)); // a missing installer fails here
  assets[name] = createHash("sha256").update(bytes).digest("hex");
  console.log(`${assets[name]}  ${name}`);
}

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
writeFileSync(path.join(root, "checksums.json"), `${JSON.stringify({ version, assets }, null, 2)}\n`);
const bridge = path.join(root, "acp");
rmSync(bridge, { recursive: true, force: true });
cpSync(path.join(path.dirname(root), "app", "ui_layer", "acp"), bridge, { recursive: true });
const manifest = path.join(root, "package.json");
const pkg = JSON.parse(readFileSync(manifest, "utf8"));
pkg.version = version;
writeFileSync(manifest, `${JSON.stringify(pkg, null, 2)}\n`);
console.log(`craftbot ${version} stamped`);
