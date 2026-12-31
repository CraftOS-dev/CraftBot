// JSON-RPC 2.0 over lines of text: how an app and its agent talk (ACP).
//
// Both sides send requests. Nothing but protocol lines may reach stdout.

import { StringDecoder } from "node:string_decoder";

export const PARSE_ERROR = -32700;
export const METHOD_NOT_FOUND = -32601;
export const INVALID_PARAMS = -32602;
export const INTERNAL_ERROR = -32603;
export const AUTH_REQUIRED = -32000;
export const RESOURCE_NOT_FOUND = -32002;
export const REQUEST_CANCELLED = -32800;

export class RpcError extends Error {
  constructor(code, message, data) {
    super(message);
    this.code = code;
    this.data = data;
  }
}

export class Rpc {
  #output;
  #nextId = 1;
  #waiting = new Map();
  #running = new Map();

  /**
   * `handler(method, params, context)` answers a request or takes a
   * notification. `context.onCancel(call)` runs when the app cancels it.
   */
  constructor(input, output, handler) {
    this.#output = output;
    this.handler = handler;
    this.closed = new Promise((resolve) => {
      this.#read(input);
      input.on("end", resolve);
      input.on("close", resolve);
      input.on("error", resolve);
    });
  }

  /** Only a line feed ends a line. Node's readline also splits at U+2028 and
   *  U+2029, which JSON allows inside a text. */
  #read(input) {
    const decoder = new StringDecoder("utf8");
    let begun = [];
    input.on("data", (chunk) => {
      const parts = decoder.write(chunk).split("\n");
      for (const part of parts.slice(0, -1)) {
        begun.push(part);
        const line = begun.join("");
        begun = [];
        this.#line(line);
      }
      begun.push(parts.at(-1));
    });
    input.on("end", () => this.#line(begun.join("")));
  }

  /** An app may read lines with readline: those two characters are escaped. */
  #send(message) {
    const text = JSON.stringify({ jsonrpc: "2.0", ...message });
    this.#output.write(`${text.replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029")}\n`);
  }

  notify(method, params) {
    this.#send({ method, params });
  }

  /** Ask the app. The promise has `cancel()`: the app may close its prompt. */
  request(method, params) {
    const id = `craftbot-${this.#nextId++}`;
    const answer = new Promise((resolve, reject) => {
      this.#waiting.set(id, { resolve, reject });
      this.#send({ id, method, params });
    });
    answer.cancel = () => {
      if (this.#waiting.has(id)) this.notify("$/cancel_request", { requestId: id });
    };
    return answer;
  }

  #line(line) {
    if (!line.trim()) return;
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      this.#send({ id: null, error: { code: PARSE_ERROR, message: "Not valid JSON" } });
      return;
    }
    if (!message || typeof message !== "object") return;
    if (message.method === "$/cancel_request") {
      this.#running.get(message.params?.requestId)?.();
    } else if (message.method) {
      void this.#answer(message);
    } else if (this.#waiting.has(message.id)) {
      const { resolve, reject } = this.#waiting.get(message.id);
      this.#waiting.delete(message.id);
      if (message.error) reject(new RpcError(message.error.code, message.error.message, message.error.data));
      else resolve(message.result);
    }
  }

  async #answer({ id, method, params }) {
    const isRequest = id !== undefined && id !== null;
    const context = {
      onCancel: (call) => isRequest && this.#running.set(id, call),
    };
    try {
      const result = await this.handler(method, params ?? {}, context);
      if (isRequest) this.#send({ id, result: result ?? {} });
    } catch (error) {
      if (!isRequest) return;
      const known = error instanceof RpcError;
      this.#send({
        id,
        error: {
          code: known ? error.code : INTERNAL_ERROR,
          message: error?.message || "Internal error",
          ...(known && error.data !== undefined ? { data: error.data } : {}),
        },
      });
    } finally {
      this.#running.delete(id);
    }
  }
}
