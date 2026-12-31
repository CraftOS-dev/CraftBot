// What `craftbot.py acp` runs:
//
//   node main.mjs --state-dir DIR --launcher JSON --version V

import { parseArgs } from "node:util";
import { serve } from "./serve.mjs";

const { values } = parseArgs({
  options: {
    "state-dir": { type: "string" },
    launcher: { type: "string" },
    version: { type: "string", default: "" },
    port: { type: "string" }, // tests: a CraftBot without a ui.json
  },
});
await serve({
  stateDir: values["state-dir"],
  launcher: JSON.parse(values.launcher),
  version: values.version,
  port: values.port ? Number(values.port) : null,
});
process.exit(0);
