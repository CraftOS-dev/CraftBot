// The CraftBot on this computer: is it installed and set up, does it run,
// and the connection to it.
//
// CraftBot can need minutes to start, and an app waits only seconds for its
// agent. So nothing here blocks the app: `start()` works in the background
// and `ready()` is awaited only when a message must be delivered.

import { spawn } from "node:child_process";
import { EventEmitter } from "node:events";
import { readFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { WebSocketClient } from "./ws.mjs";

// Version of the frames (acp_clients.py PROTOCOL).
const PROTOCOL = 1;
const RECONNECT_MS = [500, 1000, 2000, 4000, 8000];
const HELLO_MS = 15_000;
const PING_MS = 30_000;
// CraftBot reads messages up to 100 MB (browser_adapter.py). Files grow by a
// third on the way.
const MESSAGE_BYTES = 100 * 1024 * 1024;
const TURNED_OFF = 'CraftBot does not accept other apps now. To change this, turn on "Let other apps use CraftBot" in CraftBot, in Settings > Security.';

/** An error whose text the user reads. `code` says what kind it is. */
export class CraftBotError extends Error {
  constructor(message, code = "unavailable") {
    super(message);
    this.code = code;
  }
}

export function readJson(file) {
  try {
    return JSON.parse(readFileSync(file, "utf8"));
  } catch {
    return null;
  }
}

/**
 * Events: "frame" (one frame of an open chat), "up", "down".
 *
 * `launcher` runs CraftBot commands: `{ program, args, cwd, env }`, or null
 * when CraftBot is not installed. `port` is given only by tests.
 */
export class CraftBot extends EventEmitter {
  #socket = null;
  #connecting = null;
  #trying = null;
  #requests = new Map();
  #nextId = 1;
  #closed = false;

  constructor({ stateDir, launcher, missing = "CraftBot is not installed.", port = null }) {
    super();
    this.stateDir = stateDir;
    this.launcher = launcher;
    this.missing = missing;
    this.port = port;
    this.info = null;
    // Counts the connections: a chat is open on one of them.
    this.connection = 0;
  }

  // ── installed, set up ──

  get installed() {
    return this.launcher !== null;
  }

  /** "missing", "needed" (its first setup is not done) or "done". */
  get setup() {
    if (!this.installed) return "missing";
    if (this.connected) return this.info.setupNeeded ? "needed" : "done";
    const saved = readJson(path.join(this.stateDir, "app", "config", "onboarding_config.json"));
    return saved?.hard_completed ? "done" : "needed";
  }

  /** Ask the running CraftBot again: the user may have finished its setup. */
  async refresh() {
    if (this.connected) this.info = await this.request("status");
  }

  /** Run a CraftBot command (`craftbot.py <args>`) with no window. */
  run(args, { onLine } = {}) {
    const { program, args: before, cwd, env } = this.launcher;
    return new Promise((resolve) => {
      const child = spawn(program, [...before, ...args], {
        cwd,
        env: env ?? process.env,
        stdio: ["ignore", "pipe", "pipe"],
        windowsHide: true,
      });
      let output = "";
      const read = (chunk) => {
        output = (output + chunk).slice(-8000);
        onLine?.(String(chunk));
      };
      child.stdout.on("data", read);
      child.stderr.on("data", read);
      child.on("error", (error) => resolve({ code: -1, output: String(error.message) }));
      child.on("exit", (code) => resolve({ code: code ?? 1, output }));
    });
  }

  // ── the connection ──

  get connected() {
    return this.#socket !== null;
  }

  /** Start CraftBot when needed and connect, in the background. */
  start() {
    this.ready().catch(() => {}); // the next message reports it
  }

  /** Connected: CraftBot runs and can take a message. */
  async ready() {
    if (this.#socket) return;
    this.#connecting ??= this.#open().finally(() => {
      this.#connecting = null;
    });
    await this.#connecting;
  }

  async #open() {
    if (!this.installed) throw new CraftBotError(this.missing, "setup");
    if (await this.#tryConnect()) return;
    // Do not start it only to be refused.
    const security = readJson(path.join(this.stateDir, "app", "config", "security.json"));
    if (security?.overrides?.allow_other_apps === false) throw new CraftBotError(TURNED_OFF, "off");
    const { code, output } = await this.run(["acp", "--start"]);
    if (code !== 0) {
      const why = lastLines(output);
      throw new CraftBotError(
        `CraftBot did not start.${why ? `\n${why}` : ""}\nSee its log with: craftbot logs`,
      );
    }
    // It answers its page a moment before its socket.
    for (let i = 0; i < 40; i++) {
      if (await this.#tryConnect()) return;
      await sleep(500);
    }
    throw new CraftBotError("CraftBot started, but it does not answer. See its log with: craftbot logs");
  }

  #backendPort() {
    if (this.port) return this.port;
    const ui = readJson(path.join(this.stateDir, "ui.json"));
    return Number.isInteger(ui?.backend_port) ? ui.backend_port : null;
  }

  /** False when CraftBot is not running. Throws when it is too old, or when
   *  the user does not let other apps use it. There is
   *  one connection: whoever asks while one is made waits for that one. */
  async #tryConnect() {
    if (this.#socket) return true;
    this.#trying ??= this.#connect().finally(() => {
      this.#trying = null;
    });
    return this.#trying;
  }

  async #connect() {
    const port = this.#backendPort();
    if (!port) return false;
    let token;
    try {
      token = (await readFile(path.join(this.stateDir, "run", `session-${port}.token`), "utf8")).trim();
    } catch {
      return false;
    }
    let socket;
    try {
      socket = await WebSocketClient.connect({
        port,
        path: "/ws?client=acp",
        protocols: ["craftbot", `craftbot-auth.${token}`],
      });
    } catch {
      return false;
    }
    const hello = await firstMessage(socket, HELLO_MS);
    if (hello?.type !== "acp_ready" || hello.data?.protocol !== PROTOCOL) {
      // One from before ACP answers as it does to its windows.
      socket.close();
      if (!hello) return false;
      if (hello.type === "acp_off") throw new CraftBotError(TURNED_OFF, "off");
      throw new CraftBotError("Restart CraftBot to finish its update.", "restart");
    }
    if (this.#closed) {
      socket.close();
      return false;
    }
    this.info = hello.data;
    this.connection++;
    this.#socket = socket;
    socket.on("message", (text) => this.#message(text));
    socket.on("close", () => this.#down());
    this.pinger = setInterval(() => socket.send('{"type":"ping"}'), PING_MS);
    this.pinger.unref();
    this.emit("up");
    return true;
  }

  #message(text) {
    let frame;
    try {
      frame = JSON.parse(text);
    } catch {
      return;
    }
    if (frame.type === "acp_reply") {
      const waiting = this.#requests.get(frame.requestId);
      this.#requests.delete(frame.requestId);
      if (!waiting) return;
      const error = frame.data?.error;
      if (error) waiting.reject(new CraftBotError(error.message, error.code));
      else waiting.resolve(frame.data);
    } else if (frame.type !== "pong") {
      this.emit("frame", frame);
    }
  }

  #down() {
    clearInterval(this.pinger);
    this.#socket = null;
    for (const { reject } of this.#requests.values()) {
      reject(new CraftBotError("The connection to CraftBot was lost.", "lost"));
    }
    this.#requests.clear();
    if (!this.#closed) this.emit("down");
  }

  /** Connect again after a restart or an update of CraftBot. Unlike
   *  `ready()` it does not start it: the user may have stopped it. */
  async reconnect(giveUpMs) {
    const until = Date.now() + giveUpMs;
    for (let i = 0; !this.#closed && !this.#socket; i++) {
      // First a pause: one that is stopping still answers for a moment.
      await sleep(RECONNECT_MS[Math.min(i, RECONNECT_MS.length - 1)]);
      if (await this.#tryConnect()) return true;
      if (Date.now() > until) return false;
    }
    return this.connected;
  }

  /** Ask CraftBot; it must be connected. */
  request(type, data = {}) {
    if (!this.#socket) return Promise.reject(new CraftBotError("CraftBot is not connected.", "lost"));
    const requestId = `r${this.#nextId++}`;
    const text = JSON.stringify({ ...data, type, requestId });
    // CraftBot would close the connection.
    if (Buffer.byteLength(text) > MESSAGE_BYTES) {
      return Promise.reject(new CraftBotError("The message is too large. Its files can have 70 MB together.", "too_large"));
    }
    return new Promise((resolve, reject) => {
      this.#requests.set(requestId, { resolve, reject });
      this.#socket.send(text);
    });
  }

  close() {
    this.#closed = true;
    this.#socket?.close();
  }
}

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function firstMessage(socket, timeoutMs) {
  return new Promise((resolve) => {
    const done = (value) => {
      clearTimeout(timer);
      socket.off("message", read);
      socket.off("close", closed);
      resolve(value);
    };
    const read = (text) => {
      try {
        done(JSON.parse(text));
      } catch {
        done({});
      }
    };
    const closed = () => done(null);
    const timer = setTimeout(() => done(null), timeoutMs);
    socket.on("message", read);
    socket.on("close", closed);
  });
}

/** The end of a command's output, without its terminal colors. */
function lastLines(output) {
  return output
    .replace(/\u001b\[[0-9;]*m/g, "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(-6)
    .join("\n");
}
