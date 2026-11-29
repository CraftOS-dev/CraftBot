#!/usr/bin/env node
import { main } from "../lib/craftbot.js";

main().then(
  (code) => process.exit(code),
  (error) => {
    console.error(`craftbot: ${error.message}`);
    process.exit(1);
  },
);
