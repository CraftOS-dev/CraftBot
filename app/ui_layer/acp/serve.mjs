// `craftbot acp`: CraftBot as an agent in other apps.
//
// The app starts this program and talks to it over stdin and stdout (the
// Agent Client Protocol). It has no AI in it: it passes everything on to the
// CraftBot that runs on this computer, and starts that when needed. It ends
// with the app; CraftBot, and the work in it, go on.
//
// Two ways lead here: `craftbot.py acp` (main.mjs), and `npx craftbot acp`
// (npm/), which also works before CraftBot is installed. Plain Node 18 or
// later, no packages.

import { Agent } from "./agent.mjs";
import { CraftBot } from "./craftbot.mjs";

/**
 * Serve one app until it closes.
 *
 * - `stateDir`: where CraftBot keeps its data;
 * - `launcher`: how its commands run, or null while there is no CraftBot this
 *   program can use; `missing` then says why;
 * - `install()`: installs or updates it, and resolves to its launcher (npm
 *   package only);
 * - `version`: shown to the app.
 */
export async function serve({ stateDir, launcher, missing, install = null, version, port = null }) {
  const craftbot = new CraftBot({ stateDir, launcher, missing, port });
  // Only the protocol may write to stdout.
  const output = process.stdout;
  console.log = console.info = console.debug = console.warn = console.error;
  output.on("error", () => process.exit(0)); // the app is gone
  const agent = new Agent({ craftbot, version, install, input: process.stdin, output });
  await agent.closed;
  craftbot.close();
}
