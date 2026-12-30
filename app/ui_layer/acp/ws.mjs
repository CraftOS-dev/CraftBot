// A small WebSocket client: text messages over ws://localhost.
//
// Node has its own WebSocket only from version 22, and that one cannot send
// the Origin header CraftBot's handshake asks for (ws_auth.py). The npm
// package runs on Node 18 as well and installs no packages, so the few parts
// of the protocol needed here are written out.

import { randomBytes } from "node:crypto";
import { EventEmitter } from "node:events";
import http from "node:http";

const TEXT = 1;
const CLOSE = 8;
const PING = 9;
const PONG = 10;

/** Events: "message" (text), "close". */
export class WebSocketClient extends EventEmitter {
  #socket = null;
  // What arrived and is not a whole frame yet, and how much the frame needs.
  #chunks = [];
  #size = 0;
  #need = 0;
  #parts = [];
  #closed = false;

  /** Connect; rejects when the server does not accept the connection. */
  static connect({ port, path, protocols, timeoutMs = 10_000 }) {
    return new Promise((resolve, reject) => {
      const request = http.request({
        host: "127.0.0.1",
        port,
        path,
        // Never through a proxy, also when Node takes one from the environment.
        agent: false,
        timeout: timeoutMs,
        headers: {
          Host: `localhost:${port}`,
          Origin: `http://localhost:${port}`,
          Connection: "Upgrade",
          Upgrade: "websocket",
          "Sec-WebSocket-Version": "13",
          "Sec-WebSocket-Key": randomBytes(16).toString("base64"),
          "Sec-WebSocket-Protocol": protocols.join(", "),
        },
      });
      request.on("upgrade", (_response, socket, head) => {
        const client = new WebSocketClient();
        client.#attach(socket, head);
        resolve(client);
      });
      request.on("response", (response) => {
        response.resume();
        reject(new Error(`CraftBot refused the connection (HTTP ${response.statusCode})`));
      });
      request.on("timeout", () => request.destroy(new Error("CraftBot did not answer")));
      request.on("error", reject);
      request.end();
    });
  }

  #attach(socket, head) {
    this.#socket = socket;
    socket.setTimeout(0);
    socket.setNoDelay(true);
    socket.on("data", (chunk) => this.#read(chunk));
    socket.on("close", () => this.#ended());
    socket.on("error", () => this.#ended());
    // Listeners are added by the caller first.
    if (head?.length) setImmediate(() => this.#read(head));
  }

  #ended() {
    if (this.#closed) return;
    this.#closed = true;
    this.#socket.destroy();
    this.emit("close");
  }

  send(text) {
    if (!this.#closed) this.#write(TEXT, Buffer.from(text, "utf8"));
  }

  close() {
    if (this.#closed) return;
    this.#write(CLOSE, Buffer.alloc(0));
    this.#ended();
  }

  #write(opcode, payload) {
    const size = payload.length;
    let header;
    if (size < 126) {
      header = Buffer.from([0x80 | opcode, 0x80 | size]);
    } else if (size < 65_536) {
      header = Buffer.alloc(4);
      header.writeUInt16BE(size, 2);
      header[0] = 0x80 | opcode;
      header[1] = 0x80 | 126;
    } else {
      header = Buffer.alloc(10);
      header.writeBigUInt64BE(BigInt(size), 2);
      header[0] = 0x80 | opcode;
      header[1] = 0x80 | 127;
    }
    // A client masks what it sends.
    const mask = randomBytes(4);
    const body = Buffer.allocUnsafe(size);
    for (let i = 0; i < size; i++) body[i] = payload[i] ^ mask[i & 3];
    this.#socket.write(Buffer.concat([header, mask, body]));
  }

  #read(chunk) {
    this.#chunks.push(chunk);
    this.#size += chunk.length;
    // A long frame comes in many chunks: they are joined once, at its end.
    if (this.#size < this.#need) return;
    let data = Buffer.concat(this.#chunks, this.#size);
    while (!this.#closed) {
      const { start, end } = frameBounds(data);
      this.#need = end;
      if (data.length < end) break;
      const payload = data.subarray(start, end);
      const [first] = data;
      data = data.subarray(end);
      this.#frame((first & 0x80) !== 0, first & 0x0f, payload);
    }
    this.#chunks = [data];
    this.#size = data.length;
  }

  #frame(final, opcode, payload) {
    if (opcode === PING) return this.#write(PONG, payload);
    if (opcode === PONG) return;
    if (opcode === CLOSE) return this.close();
    this.#parts.push(Buffer.from(payload));
    if (!final) return;
    const text = Buffer.concat(this.#parts).toString("utf8");
    this.#parts = [];
    this.emit("message", text);
  }
}

/** Where the payload of the frame at the start of `data` begins and ends. For
 *  a header that is not whole yet, `end` is how much is needed to read it. */
function frameBounds(data) {
  if (data.length < 2) return { start: 2, end: 2 };
  const size = data[1] & 0x7f;
  if (size < 126) return { start: 2, end: 2 + size };
  const start = size === 126 ? 4 : 10;
  if (data.length < start) return { start, end: start };
  return { start, end: start + (size === 126 ? data.readUInt16BE(2) : Number(data.readBigUInt64BE(2))) };
}
