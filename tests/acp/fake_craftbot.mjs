// A stand-in for the running CraftBot: the /ws?client=acp endpoint
// (acp_clients.py), answered by the test. No packages, like the bridge.

import { createHash } from "node:crypto";
import http from "node:http";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";

const GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";

/** An empty data folder of a CraftBot that is set up (or not). */
export function stateDir({ setUp = true } = {}) {
  const dir = mkdtempSync(path.join(os.tmpdir(), "craftbot-acp-"));
  mkdirSync(path.join(dir, "app", "config"), { recursive: true });
  mkdirSync(path.join(dir, "run"));
  writeFileSync(path.join(dir, "app", "config", "onboarding_config.json"), JSON.stringify({ hard_completed: setUp }));
  return dir;
}

/** The path of a new, empty project folder. */
export const projectDir = () => mkdtempSync(path.join(os.tmpdir(), "craftbot project 計画 "));

export class FakeCraftBot {
  /** `answers[type](data, bot)` gives the reply to a request. */
  constructor(dir, answers = {}, hello = { protocol: 1, version: "1.5.0", setupNeeded: false }) {
    this.dir = dir;
    this.hello = { type: "acp_ready", data: hello };
    this.requests = [];
    this.connections = 0;
    this.answers = {
      options: () => ({ commands: [{ name: "help", description: "Help", hint: "" }], reasoning: { model: "m", choices: ["low", "high"], current: "high" } }),
      session_open: (data) => ({
        created: data.create, session: { id: data.sessionId }, busy: false, problems: [], commands: [], reasoning: { model: "m", choices: ["low", "high"], current: "high" },
        todos: [], approvals: [], messages: Object.fromEntries((data.awaiting ?? []).map((id) => [id, { state: "unknown" }])), history: [],
      }),
      ...answers,
    };
  }

  async start(port = 0) {
    this.sockets = new Set();
    this.server = http.createServer();
    this.server.on("upgrade", (request, socket) => {
      this.headers = request.headers;
      this.url = request.url;
      const accept = createHash("sha1").update(request.headers["sec-websocket-key"] + GUID).digest("base64");
      socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\nSec-WebSocket-Protocol: craftbot\r\n\r\n`);
      this.sockets.add(socket);
      this.connections++;
      socket.chats = new Set(); // open on this connection
      socket.on("close", () => this.sockets.delete(socket));
      socket.on("error", () => {});
      this.#read(socket);
      this.send(this.hello, { to: [socket] });
    });
    await new Promise((resolve) => this.server.listen(port, "127.0.0.1", resolve));
    this.port = this.server.address().port;
    writeFileSync(path.join(this.dir, "run", `session-${this.port}.token`), "secret-token");
    writeFileSync(path.join(this.dir, "ui.json"), JSON.stringify({ url: "http://localhost:1", backend_port: this.port }));
    return this;
  }

  async stop() {
    for (const socket of this.sockets) socket.destroy();
    await new Promise((resolve) => this.server.close(resolve));
  }

  /** To the connections the frame's chat is open on, as CraftBot does.
   *  `pieces`: send the frame in several parts. */
  send(frame, { pieces = 1, to = null } = {}) {
    const chat = frame.data?.sessionId ?? frame.data?.session_id;
    to ??= [...this.sockets].filter((socket) => !chat || socket.chats.has(chat));
    const body = Buffer.from(JSON.stringify(frame));
    const step = Math.ceil(body.length / pieces);
    for (let i = 0; i < pieces; i++) {
      const part = body.subarray(i * step, (i + 1) * step);
      const head = part.length < 126 ? Buffer.from([0, part.length]) : part.length < 65536 ? Buffer.alloc(4) : Buffer.alloc(10);
      if (part.length >= 65536) { head[1] = 127; head.writeBigUInt64BE(BigInt(part.length), 2); }
      else if (part.length >= 126) { head[1] = 126; head.writeUInt16BE(part.length, 2); }
      head[0] = (i === pieces - 1 ? 0x80 : 0) | (i === 0 ? 1 : 0);
      for (const socket of to) socket.write(Buffer.concat([head, part]));
    }
  }

  frame(type, data) {
    this.send({ type, data });
  }

  settle(message, outcome = "finished", error = null) {
    this.frame("message_settled", { sessionId: message.sessionId, clientId: message.clientId, outcome, error });
  }

  #read(socket) {
    let data = Buffer.alloc(0);
    socket.on("data", (chunk) => {
      data = Buffer.concat([data, chunk]);
      for (;;) {
        if (data.length < 6) return;
        let size = data[1] & 127, at = 2;
        if (size === 126) { size = data.readUInt16BE(2); at = 4; } else if (size === 127) { size = Number(data.readBigUInt64BE(2)); at = 10; }
        if (data.length < at + 4 + size) return;
        const mask = data.subarray(at, at + 4), body = Buffer.from(data.subarray(at + 4, at + 4 + size)).map((b, i) => b ^ mask[i & 3]);
        const opcode = data[0] & 15;
        data = data.subarray(at + 4 + size);
        if (opcode === 1) this.#request(JSON.parse(Buffer.from(body).toString("utf8")), socket);
      }
    });
  }

  #request(message, socket) {
    if (message.type === "ping") return;
    this.requests.push(message);
    if (message.type === "session_open") socket.chats.add(message.sessionId);
    else if (message.sessionId && !socket.chats.has(message.sessionId)) {
      const error = { code: "session_unknown", message: "This chat is not open here." };
      return this.send({ type: "acp_reply", requestId: message.requestId, data: { error } }, { to: [socket] });
    }
    const reply = (this.answers[message.type] ?? (() => ({})))(message, this);
    if (reply !== undefined) this.send({ type: "acp_reply", requestId: message.requestId, data: reply }, { to: [socket] });
  }

  asked(type) {
    return this.requests.filter((r) => r.type === type);
  }
}
