// CraftBot's frames as ACP session updates, and ACP messages as CraftBot's.
//
// One `Translator` follows one chat. It is plain logic: frames go in, updates
// come out through `emit`.

import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

/** How much of an action's result an app shows. */
const RESULT_CHARS = 8_000;
/** Larger inputs and results are not sent as raw data. */
const RAW_CHARS = 200_000;

/** Actions an app sees in another form: the to-do list as its plan, a
 *  message as the message. */
const SHOWN_OTHERWISE = new Set(["update_todos", "send_message", "send_message_with_attachment"]);

const ROW_STATUS = {
  pending: "pending",
  running: "in_progress",
  completed: "completed",
  error: "failed",
  cancelled: "failed",
};

export class Translator {
  // Text already sent, by message or reasoning id: replies arrive while they
  // are written, and once more when they are complete.
  #sent = new Map();
  // Action ids the app knows.
  #rows = new Map();
  // Rows that wait for an approval.
  #asked = new Set();
  // An error card: part of the failure when the message fails right after it.
  #heldError = null;

  // File changes that are not done yet, by action id.
  #changes = new Map();

  constructor(emit) {
    this.emit = emit;
    // Ids of the messages this app sent: it shows them itself.
    this.own = new Set();
    // The user stopped the work in the app, which shows that itself.
    this.stopping = false;
  }

  /** Handle one frame. `replay`: it comes from the chat's history. */
  frame({ type, data }, { replay = false } = {}) {
    if (this.#heldError && type !== "message_settled" && type !== "session_busy") {
      this.flushError();
    }
    switch (type) {
      case "agent_stream":
        return this.#writing(data);
      case "chat_message":
        return this.#message(data, replay);
      case "action_add":
        return data.itemType === "reasoning" ? this.#reasoning(data) : this.#row(data);
      case "action_update":
        return this.#rowChanged(data);
      case "session_todos":
        return this.plan(data.todos);
      case "session_updated":
        return this.emit({
          sessionUpdate: "session_info_update",
          title: data.session.title,
          updatedAt: isoTime(data.session.lastActiveAt),
        });
    }
  }

  /** The held error card was not the end of the message: show it. */
  flushError() {
    const held = this.#heldError;
    this.#heldError = null;
    if (held) this.#say(held.messageId, held.content);
  }

  dropError() {
    this.#heldError = null;
  }

  plan(todos) {
    this.emit({
      sessionUpdate: "plan",
      entries: (todos ?? []).map((todo) => ({
        content: todo.status === "in_progress" && todo.active_form ? todo.active_form : todo.content,
        priority: "medium",
        status: ["pending", "in_progress", "completed"].includes(todo.status) ? todo.status : "pending",
      })),
    });
  }

  // ── text ──

  /** Send what is new of a text that grows. */
  #grow(kind, id, text) {
    const before = this.#sent.get(id) ?? "";
    if (!text || text === before) return;
    let messageId = id;
    let fresh = text;
    if (text.startsWith(before)) fresh = text.slice(before.length);
    else messageId = `${id}:final`; // it was written differently after all
    this.#sent.set(id, text);
    this.emit({ sessionUpdate: kind, messageId, content: { type: "text", text: fresh } });
  }

  #say(id, text) {
    this.#grow("agent_message_chunk", id, text);
  }

  /** A reply while the model writes it. */
  #writing(data) {
    if (data.phase === "end") {
      const kept = new Set(data.keep ?? []);
      for (const [id, status] of this.#rows) {
        // Prepared, and then not done after all.
        if (status === "pending" && !kept.has(id) && !this.#asked.has(id)) this.#setRow(id, "failed");
      }
      return;
    }
    if (data.reasoning) this.#grow("agent_thought_chunk", data.reasoning.id, data.reasoning.text);
    for (const message of data.messages ?? []) this.#say(message.id, message.text);
    for (const action of data.actions ?? []) {
      if (!action.done || this.#rows.has(action.id) || SHOWN_OTHERWISE.has(action.name)) continue;
      this.#rows.set(action.id, "pending");
      this.emit({
        sessionUpdate: "tool_call",
        toolCallId: action.id,
        title: action.description || readable(action.name),
        name: action.name,
        ...(action.kind ? { kind: action.kind } : {}),
        status: "pending",
      });
    }
  }

  #reasoning(item) {
    this.#grow("agent_thought_chunk", item.id, item.output ?? "");
  }

  #message(message, replay) {
    const { style, clientId, content } = message;
    if (style === "user") {
      if (!replay && this.own.has(clientId)) return;
      this.emit({
        sessionUpdate: "user_message_chunk",
        messageId: message.messageId,
        content: { type: "text", text: content },
      });
      this.#files(message);
      return;
    }
    if (style !== "agent") {
      if (this.stopping && !replay) return;
      if (message.errorCategory && !replay) {
        this.#heldError = message;
        return;
      }
    }
    // A reply that was streamed has the id it was written under.
    const id = clientId && this.#sent.has(clientId) ? clientId : message.messageId;
    this.#say(id, content);
    if (message.uiArtifact) {
      this.#say(`${message.messageId}:page`, "\n\n(This reply has an interactive page. Open this chat in CraftBot to use it.)");
    }
    this.#files(message);
  }

  #files(message) {
    for (const file of message.attachments ?? []) {
      this.emit({
        sessionUpdate: message.style === "user" ? "user_message_chunk" : "agent_message_chunk",
        messageId: `${message.messageId}:files`,
        content: {
          type: "resource_link",
          uri: pathToFileURL(file.file).href,
          name: file.name,
          ...(file.type ? { mimeType: file.type } : {}),
          ...(file.size ? { size: file.size } : {}),
        },
      });
    }
  }

  // ── actions ──

  #setRow(id, status, more = {}) {
    this.#rows.set(id, status);
    this.emit({ sessionUpdate: "tool_call_update", toolCallId: id, status, ...more });
  }

  /** The action an approval is about, shown as waiting. */
  waiting(id, title) {
    this.#asked.add(id);
    if (this.#rows.has(id)) return;
    this.#rows.set(id, "pending");
    this.emit({ sessionUpdate: "tool_call", toolCallId: id, title, status: "pending" });
  }

  /** `own`: no action follows in this chat that ends the row. */
  answered(id, { allowed, own }) {
    this.#asked.delete(id);
    if (!allowed) this.#setRow(id, "failed");
    else if (own) this.#setRow(id, "completed");
  }

  #row(item) {
    if (SHOWN_OTHERWISE.has(item.action)) return;
    const known = this.#rows.has(item.id);
    const status = ROW_STATUS[item.status] ?? "in_progress";
    const input = ownInputs(parsed(item.input));
    this.#rows.set(item.id, status);
    const change = fileChange(item, input);
    if (change && status === "in_progress") this.#changes.set(item.id, change);
    this.emit({
      sessionUpdate: known ? "tool_call_update" : "tool_call",
      toolCallId: item.id,
      title: item.description || item.name,
      kind: item.kind ?? "other",
      status,
      ...(item.action ? { name: item.action } : {}),
      ...(item.paths?.length ? { locations: item.paths.map((p) => ({ path: p })) } : {}),
      ...raw("rawInput", input ?? item.input, item.input),
      ...(change ? { content: [change] } : {}),
      ...this.#result(item, change),
    });
  }

  #rowChanged(item) {
    if (!this.#rows.has(item.id)) return;
    const status = ROW_STATUS[item.status] ?? "in_progress";
    if (status === "in_progress") {
      if (item.background?.detail) {
        this.emit({
          sessionUpdate: "tool_call_update",
          toolCallId: item.id,
          status,
          content: [text(item.background.detail)],
        });
      }
      return;
    }
    const change = status === "completed" ? this.#changes.get(item.id) : null;
    this.#changes.delete(item.id);
    this.#setRow(item.id, status, this.#result(item, change));
  }

  /** What an ended action returned. A file change shows itself. */
  #result(item, change) {
    if (item.output == null && !item.error) return {};
    const output = parsed(item.output);
    const shown = change && !item.error ? [change] : [text(resultText(output ?? item.output, item.error))];
    return { content: shown, ...raw("rawOutput", output ?? item.output, item.output) };
  }
}

const text = (value) => ({ type: "content", content: { type: "text", text: value } });

function parsed(value) {
  if (typeof value !== "string") return value ?? null;
  try {
    return JSON.parse(value);
  } catch {
    return null;
  }
}

/** An action's inputs without CraftBot's internal ones ("_session_id"). */
function ownInputs(input) {
  if (!input || typeof input !== "object" || Array.isArray(input)) return input;
  return Object.fromEntries(Object.entries(input).filter(([name]) => !name.startsWith("_")));
}

function raw(key, value, source) {
  if (value == null || (typeof source === "string" && source.length > RAW_CHARS)) return {};
  return { [key]: value };
}

const readable = (name) => {
  const words = name.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};

/** A file change with its old and new text, from the action's own input. */
function fileChange(item, input) {
  const file = item.paths?.[0];
  if (!input || !file || item.kind !== "edit") return null;
  if (typeof input.old_string === "string" && typeof input.new_string === "string" && !input.regex) {
    return { type: "diff", path: file, oldText: input.old_string, newText: input.new_string };
  }
  if (typeof input.content === "string" && item.oldTextKnown) {
    const old = item.oldText;
    const added = input.mode === "append" ? `${old ?? ""}${input.content}` : input.content;
    return { type: "diff", path: file, oldText: old, newText: added };
  }
  return null;
}

function resultText(output, error) {
  let shown;
  if (output && typeof output === "object") {
    const streams = [output.stdout, output.stderr].filter((s) => typeof s === "string" && s.trim());
    if (streams.length) shown = fenced(streams.join("\n"));
    else if (typeof output.content === "string" && output.content) shown = fenced(output.content);
    else shown = output.result ?? output.message ?? output;
  } else {
    shown = output;
  }
  if (typeof shown !== "string") shown = shown == null ? "" : fenced(JSON.stringify(shown, null, 2));
  return [error, shown].filter(Boolean).join("\n\n") || "Done";
}

function fenced(value) {
  const cut = value.length > RESULT_CHARS ? `${value.slice(0, RESULT_CHARS)}\n… (${value.length} characters)` : value;
  // A fence longer than any in the text.
  const longest = Math.max(2, ...[...cut.matchAll(/`+/g)].map((m) => m[0].length));
  const fence = "`".repeat(longest + 1);
  return `${fence}\n${cut}\n${fence}`;
}

export function isoTime(value) {
  if (!value) return undefined;
  // CraftBot writes UTC times without a zone.
  const date = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

// ── what the user writes ──

/** An ACP message as CraftBot takes it: its text and its files. */
export function userMessage(blocks) {
  const words = [];
  const attachments = [];
  for (const block of blocks ?? []) {
    if (block.type === "text") {
      words.push(block.text);
    } else if (block.type === "image" || block.type === "audio") {
      attachments.push(attachment(block.data, block.mimeType, block.uri));
    } else if (block.type === "resource_link") {
      words.push(localPath(block.uri) ?? block.uri);
    } else if (block.type === "resource") {
      const { uri, text: content, blob, mimeType } = block.resource ?? {};
      if (typeof content === "string") words.push(`\n${localPath(uri) ?? uri}:\n${fencedWhole(content)}\n`);
      else if (blob) attachments.push(attachment(blob, mimeType, uri));
    }
  }
  return { content: joined(words), attachments };
}

/** Pieces of one message: a file named in the middle of a sentence arrives
 *  as its own piece, and the text around it brings its own spaces. */
function joined(words) {
  let all = "";
  for (const word of words) {
    if (all && word && !/\s$/.test(all) && !/^[\s.,;:!?)]/.test(word)) all += " ";
    all += word;
  }
  return all.trim();
}

function fencedWhole(value) {
  const longest = Math.max(2, ...[...value.matchAll(/`+/g)].map((m) => m[0].length));
  const fence = "`".repeat(longest + 1);
  return `${fence}\n${value}\n${fence}`;
}

function localPath(uri) {
  if (typeof uri !== "string" || !uri.startsWith("file:")) return null;
  try {
    return fileURLToPath(uri.split("#")[0]);
  } catch {
    return null;
  }
}

function attachment(data, mimeType, uri) {
  const type = mimeType || "application/octet-stream";
  const given = localPath(uri) ?? uri;
  const name = given ? path.basename(String(given).split("?")[0]) : "";
  return {
    name: name || `attachment.${type.split("/")[1]?.replace(/[^a-z0-9]/gi, "") || "bin"}`,
    type,
    size: Buffer.byteLength(data ?? "", "base64"),
    content: data ?? "",
  };
}

// ── question sets ──

/** CraftBot's questions as one form. */
export function questionForm(message) {
  const properties = {};
  message.questions.forEach((question, i) => {
    const options = question.options.map((option) => ({ const: option, title: option }));
    properties[`q${i + 1}`] = question.multiSelect
      ? { type: "array", title: question.question, items: { anyOf: options } }
      : { type: "string", title: question.question, oneOf: options };
    if (question.allowFreeText) {
      properties[`q${i + 1}_other`] = { type: "string", title: "Another answer", description: question.question };
    }
  });
  return {
    message: message.content || message.questions[0].question,
    requestedSchema: { type: "object", properties },
  };
}

/** The filled form as CraftBot's answers: one list for each question, null
 *  for one the user left empty. */
export function formAnswers(questions, content) {
  return questions.map((question, i) => {
    const picked = content?.[`q${i + 1}`];
    const typed = String(content?.[`q${i + 1}_other`] ?? "").trim();
    const known = (Array.isArray(picked) ? picked : [picked]).filter((p) => question.options.includes(p));
    if (typed && question.multiSelect) return [...known, typed];
    if (typed) return [typed];
    return known.length ? known : null;
  });
}

/** The questions as text, for an app that has no forms. */
export function questionText(questions) {
  return questions
    .map((q) => `**${q.question}**\n${q.options.map((o) => `- ${o}`).join("\n")}`)
    .join("\n\n");
}
