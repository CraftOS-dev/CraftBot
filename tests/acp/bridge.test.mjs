// The bridge between other apps and CraftBot (app/ui_layer/acp): what an app
// sends and gets over the Agent Client Protocol, with a fake CraftBot behind.

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { createInterface } from "node:readline";
import { afterEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import { CraftBot } from "../../app/ui_layer/acp/craftbot.mjs";
import { FakeCraftBot, projectDir, stateDir } from "./fake_craftbot.mjs";

const MAIN = path.join(path.dirname(fileURLToPath(import.meta.url)), "../../app/ui_layer/acp/main.mjs");
const open = [];
afterEach(async () => {
  for (const it of open.splice(0)) await it.stop();
});

/** An app that starts the bridge. `launch` is what runs CraftBot's commands. */
class App {
  constructor(dir, { launch = "process.exit(1)", answer = {}, env = {} } = {}) {
    const launcher = { program: process.execPath, args: ["-e", launch, "--"], cwd: dir };
    this.child = spawn(process.execPath, [MAIN, "--state-dir", dir, "--launcher", JSON.stringify(launcher), "--version", "1.5.0"], { stdio: ["pipe", "pipe", "pipe"], windowsHide: true, env: { ...process.env, ...env } });
    this.updates = [];
    this.notes = [];
    this.asked = [];
    this.stderr = "";
    this.waiting = new Map();
    this.next = 1;
    this.child.stderr.on("data", (text) => (this.stderr += text));
    createInterface({ input: this.child.stdout }).on("line", async (line) => {
      const message = JSON.parse(line); // anything else on stdout fails here
      if (message.method === "session/update") this.updates.push(message.params.update);
      else if (message.method && message.id !== undefined) {
        this.asked.push(message);
        const result = await answer[message.method]?.(message.params, message.id);
        if (result?.error) this.write({ id: message.id, error: result.error });
        else if (result !== undefined) this.write({ id: message.id, result });
      } else if (message.method) this.notes.push(message);
      else {
        const { resolve, reject } = this.waiting.get(message.id);
        if (message.error) reject(Object.assign(new Error(message.error.message), { code: message.error.code }));
        else resolve(message.result);
      }
    });
    open.push(this);
  }

  write(message) {
    this.child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
  }

  request(method, params) {
    const id = this.next++;
    this.write({ id, method, params });
    return new Promise((resolve, reject) => this.waiting.set(id, { resolve, reject }));
  }

  notify(method, params) {
    this.write({ method, params });
  }

  init(clientCapabilities = {}) {
    return this.request("initialize", { protocolVersion: 1, clientCapabilities, clientInfo: { name: "ed", title: "Ed" } });
  }

  of(kind) {
    return this.updates.filter((u) => u.sessionUpdate === kind);
  }

  text(kind = "agent_message_chunk") {
    return this.of(kind).map((u) => u.content.text ?? "").join("");
  }

  async stop() {
    this.child.stdin.end();
    if (this.child.exitCode === null) await new Promise((resolve) => this.child.once("exit", resolve));
  }
}

async function until(what, check) {
  for (let i = 0; i < 400; i++) {
    const value = check();
    if (value) return value;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  assert.fail(`never happened: ${what}`);
}

const words = (text) => [{ type: "text", text }];

/** An app with a chat, and the CraftBot behind it. */
async function chat({ answers, capabilities, answer, env } = {}) {
  const bot = await new FakeCraftBot(stateDir(), answers).start();
  open.push(bot);
  const app = new App(bot.dir, { answer, env });
  await app.init(capabilities);
  const cwd = projectDir();
  const { sessionId } = await app.request("session/new", { cwd, mcpServers: [] });
  const say = (text) => app.request("session/prompt", { sessionId, prompt: typeof text === "string" ? words(text) : text });
  const message = (n = 0) => until("the message", () => bot.asked("message")[n]);
  return { app, bot, cwd, sessionId, say, message };
}

const row = (sessionId, more) => ({ id: "a1", name: "Write file", action: "write_file", kind: "edit", itemType: "action", status: "running", sessionId, ...more });

test("an app that only looks does not start CraftBot", async () => {
  const dir = stateDir();
  const mark = path.join(dir, "started");
  const app = new App(dir, { launch: `require("fs").writeFileSync(${JSON.stringify(mark)}, "")` });
  const { protocolVersion, agentInfo, authMethods } = await app.init({ auth: { terminal: true } });
  assert.equal(protocolVersion, 1);
  assert.deepEqual(agentInfo, { name: "craftbot", title: "CraftBot", version: "1.5.0" });
  assert.deepEqual(authMethods.map((m) => m.type), ["terminal", undefined]);
  await app.stop();
  assert.equal(existsSync(mark), false);
  assert.equal(app.stderr, "");
});

test("setup that is not done is a sign-in error, and names the way", async () => {
  const app = new App(stateDir({ setUp: false }));
  const { authMethods } = await app.init();
  assert.deepEqual(authMethods.map((m) => m.id), ["setup-window"]);
  assert.deepEqual(await app.request("auth/status", {}), { state: "unauthenticated" });
  await assert.rejects(app.request("session/new", { cwd: projectDir(), mcpServers: [] }), { code: -32000 });
});

test("the project folder must be a real folder", async () => {
  const app = new App(stateDir());
  await app.init();
  await assert.rejects(app.request("session/new", { cwd: "src", mcpServers: [] }), { code: -32602 });
  await assert.rejects(app.request("session/new", { cwd: path.join(projectDir(), "gone"), mcpServers: [] }), /does not exist/);
});

test("the chat is made with its first message, with all the app gave", async () => {
  const { app, bot, sessionId, cwd, say, message } = await chat();
  assert.equal(bot.url, "/ws?client=acp");
  assert.equal(bot.headers.origin, `http://localhost:${bot.port}`);
  assert.equal(bot.asked("session_open").length, 0);
  const turn = say("Hi");
  const sent = await message();
  assert.equal(sent.content, "Hi");
  const [opened] = bot.asked("session_open");
  assert.deepEqual([opened.sessionId, opened.cwd, opened.create, opened.app], [sessionId, cwd, true, "Ed"]);
  bot.settle(sent);
  assert.deepEqual(await turn, { stopReason: "end_turn" });
  assert.equal(app.of("available_commands_update").length > 0, true);
});

test("a reply comes in pieces, once", async () => {
  const { app, bot, sessionId, say, message } = await chat();
  const turn = say("Hi");
  const sent = await message();
  const stream = (reasoning, text) => bot.frame("agent_stream", { sessionId, phase: "update", reasoning: { id: "t1", text: reasoning }, actions: [], messages: text ? [{ id: "m1", text }] : [] });
  stream("I think");
  stream("I think so", "Hello");
  stream("I think so", "Hello wor");
  bot.frame("action_add", { id: "t1", itemType: "reasoning", output: "I think so.", sessionId });
  bot.frame("chat_message", { sessionId, style: "agent", messageId: "x", clientId: "m1", content: "Hello world" });
  bot.frame("chat_message", { sessionId, style: "user", messageId: "u", clientId: sent.clientId, content: "Hi" });
  bot.settle(sent);
  await turn;
  assert.deepEqual(app.of("agent_message_chunk").map((u) => u.content.text), ["Hello", " wor", "ld"]);
  assert.equal(app.text("agent_thought_chunk"), "I think so.");
  assert.equal(app.of("user_message_chunk").length, 0, "the app shows its own message itself");
});

test("a written file shows its old and new text", async () => {
  const { app, bot, sessionId, cwd, say, message } = await chat();
  const turn = say("Go");
  const sent = await message();
  const file = path.join(cwd, "a.txt");
  bot.frame("action_add", row(sessionId, { description: "Wrote a.txt", input: JSON.stringify({ file_path: "a.txt", content: "new", _session_id: "x" }), paths: [file], oldText: "old", oldTextKnown: true }));
  bot.frame("action_update", { id: "a1", sessionId, status: "completed", output: '{"status":"success"}' });
  bot.frame("action_add", row(sessionId, { id: "a2", action: "run_shell", kind: "execute", name: "Run shell", input: '{"command":"ls"}' }));
  bot.frame("action_update", { id: "a2", sessionId, status: "error", output: '{"stdout":"``` x","stderr":"bad"}', error: "exit 1" });
  bot.frame("action_add", row(sessionId, { id: "a3", action: "send_message", kind: "other", name: "Send message" }));
  bot.settle(sent);
  await turn;
  const [first, second] = app.of("tool_call");
  assert.deepEqual([first.title, first.kind, first.locations], ["Wrote a.txt", "edit", [{ path: file }]]);
  assert.deepEqual(first.rawInput, { file_path: "a.txt", content: "new" });
  assert.equal(app.of("tool_call").length, 2, "a message is no action");
  const [done, failed] = app.of("tool_call_update");
  assert.deepEqual(done.content, [{ type: "diff", path: file, oldText: "old", newText: "new" }]);
  assert.equal(second.kind, "execute");
  assert.equal(failed.status, "failed");
  assert.equal(failed.content[0].content.text, "exit 1\n\n````\n``` x\nbad\n````");
});

test("a failed message is an error with CraftBot's text, shown once", async () => {
  const { app, bot, sessionId, say, message } = await chat();
  const turn = say("Go");
  const sent = await message();
  bot.frame("chat_message", { sessionId, style: "system", messageId: "e", errorCategory: "auth", content: "Invalid API key" });
  bot.settle(sent, "failed", { category: "auth", message: "Invalid API key" });
  await assert.rejects(turn, { code: -32000, message: "Invalid API key" });
  assert.equal(app.text(), "");
  // An error that did not end the message is part of the conversation.
  const again = say("Again");
  const next = await message(1);
  bot.frame("chat_message", { sessionId, style: "system", messageId: "e2", errorCategory: "server", content: "A retry was needed" });
  bot.frame("chat_message", { sessionId, style: "agent", messageId: "ok", content: "Done" });
  bot.settle(next);
  await again;
  assert.equal(app.text(), "A retry was neededDone");
});

test("an approval is asked in the app and ends its row", async () => {
  let decide;
  const { app, bot, sessionId, say, message } = await chat({ answer: { "session/request_permission": () => new Promise((resolve) => (decide = resolve)) } });
  const turn = say("Go");
  const sent = await message();
  const request = (id, run) => ({ id, run_id: run, session_id: sessionId, action_display_name: "Run shell", effects: ["execute"], reason: "high_risk", reason_detail: "", inputs: { command: "rm x" } });
  bot.frame("security_approval_request", request("p1", "run1"));
  await until("asked", () => decide);
  assert.deepEqual([app.asked[0].params.toolCall.toolCallId, app.asked[0].params.toolCall.title], ["run1", "rm x"]);
  decide({ outcome: { outcome: "selected", optionId: "deny" } });
  const answer = await until("answer", () => bot.asked("security_approval_response")[0]);
  assert.deepEqual([answer.id, answer.decision], ["p1", "deny"]);
  bot.frame("security_approval_resolved", { id: "p1", decision: "deny" });
  // Answered in CraftBot first: the app's prompt closes.
  bot.frame("security_approval_request", request("p2", "run2"));
  await until("asked again", () => app.asked.length === 2);
  bot.frame("security_approval_resolved", { id: "p2", decision: "allow_once" });
  bot.frame("action_add", row(sessionId, { id: "run2", action: "run_shell", name: "Run shell", kind: "execute" }));
  bot.settle(sent);
  await turn;
  assert.deepEqual(app.notes.at(-1).params, { requestId: app.asked[1].id });
  assert.deepEqual(app.of("tool_call").map((u) => u.toolCallId), ["run1", "run2"]);
  assert.deepEqual(app.of("tool_call_update").map((u) => [u.toolCallId, u.status]), [["run1", "failed"], ["run2", "in_progress"]]);
});

test("questions are a form, and the turn waits for its answer", async () => {
  const questions = [{ question: "Color?", options: ["Red", "Blue"], allowFreeText: true }, { question: "Sizes?", options: ["S", "M"], multiSelect: true }, { question: "Why?", options: ["a", "b"] }];
  const { bot, sessionId, app, say, message } = await chat({ capabilities: { elicitation: { form: {} } }, answer: { "elicitation/create": () => ({ action: "accept", content: { q1: "Red", q1_other: "Green", q2: ["S", "nope"] } }) } });
  let ended = false;
  const turn = say("Go").finally(() => (ended = true));
  const sent = await message();
  bot.frame("chat_message", { sessionId, style: "agent", messageId: "q", content: "Tell me", questions });
  bot.settle(sent);
  const answer = await until("answers", () => bot.asked("question_response")[0]);
  assert.deepEqual([answer.messageId, answer.answers], ["q", [["Green"], ["S"], null]]);
  assert.equal(ended, false);
  const { properties } = app.asked[0].params.requestedSchema;
  assert.deepEqual(Object.keys(properties), ["q1", "q1_other", "q2", "q3"]);
  bot.settle(answer);
  assert.deepEqual(await turn, { stopReason: "end_turn" });
});

test("stop ends the turn when the work has really ended", async () => {
  const { app, bot, sessionId, say, message } = await chat();
  let ended = false;
  const turn = say("Go").finally(() => (ended = true));
  const sent = await message();
  app.notify("session/cancel", { sessionId });
  await until("stop", () => bot.asked("session_stop").length);
  assert.equal(ended, false);
  bot.frame("chat_message", { sessionId, style: "system", messageId: "s", content: "Run stopped." });
  bot.settle(sent, "stopped");
  assert.deepEqual(await turn, { stopReason: "cancelled" });
  assert.equal(app.text(), "");
});

test("files, links and pictures reach CraftBot", async () => {
  const { bot, cwd, say, message } = await chat();
  const file = path.join(cwd, "my file.md");
  const { href } = new URL(`file:///${file.replaceAll("\\", "/").replace(/^\//, "")}`);
  const turn = say([
    { type: "text", text: "Read" },
    { type: "resource_link", uri: href, name: "my file.md" },
    { type: "text", text: ", then this:" },
    { type: "resource", resource: { uri: href, text: "a ``` b" } },
    { type: "image", data: "AAAA", mimeType: "image/png" },
  ]);
  const sent = await message();
  assert.equal(sent.content, `Read ${file}, then this:\n${file}:\n\`\`\`\`\na \`\`\` b\n\`\`\`\``);
  assert.deepEqual(sent.attachments, [{ name: "attachment.png", type: "image/png", size: 3, content: "AAAA" }]);
  bot.settle(sent);
  await turn;
});

test("an old chat comes back with its history, whatever its size", async () => {
  const big = "語".repeat(90_000);
  const answers = {
    session_open: (data, bot) => {
      const reply = {
        session: {}, problems: ["The tool server 'x' was not started: why"], commands: [], reasoning: null, todos: [{ content: "One", status: "in_progress", active_form: "Doing one" }], approvals: [], messages: {},
        history: [
          { type: "chat_message", data: { style: "user", messageId: "1", content: "Hi", sessionId: data.sessionId } },
          { type: "action_add", data: row(data.sessionId, { status: "completed", output: "{}" }) },
          { type: "chat_message", data: { style: "agent", messageId: "2", content: big, sessionId: data.sessionId } },
        ],
      };
      bot.send({ type: "acp_reply", requestId: data.requestId, data: reply }, { pieces: 3 });
    },
  };
  const bot = await new FakeCraftBot(stateDir(), answers).start();
  open.push(bot);
  const app = new App(bot.dir);
  await app.init({ session: { notices: {} } });
  await app.request("session/load", { sessionId: "old-chat", cwd: projectDir(), mcpServers: [{ name: "t", command: "/t", args: ["-x"], env: [{ name: "K", value: "v" }] }] });
  assert.deepEqual(app.updates.slice(0, 5).map((u) => u.sessionUpdate), ["user_message_chunk", "tool_call", "agent_message_chunk", "plan", "notice"]);
  assert.equal(app.text(), big);
  assert.deepEqual(app.of("plan")[0].entries, [{ content: "Doing one", priority: "medium", status: "in_progress" }]);
  const [opened] = bot.asked("session_open");
  assert.equal(opened.create, false);
  assert.deepEqual(opened.toolServers, [{ name: "t", transport: "stdio", command: "/t", args: ["-x"], env: { K: "v" } }]);
});

test("the reasoning level can be picked before and after the first message", async () => {
  const answers = { session_reasoning_set: ({ effort }) => ({ reasoning: { model: "m", choices: ["low", "high"], current: effort } }) };
  const { app, bot, sessionId, say, message } = await chat({ answers });
  const pick = (configId, value) => app.request("session/set_config_option", { sessionId, configId, value });
  const { configOptions } = await pick("reasoning", "low");
  assert.deepEqual(configOptions.map((o) => [o.id, o.currentValue]), [["model", "m"], ["reasoning", "low"]]);
  await assert.rejects(pick("model", "other"), /for all chats/);
  const turn = say("Hi");
  bot.settle(await message());
  await turn;
  assert.equal(bot.asked("session_open")[0].reasoningEffort, "low");
  await pick("reasoning", "high");
  assert.equal(bot.asked("session_reasoning_set")[0].effort, "high");
});

test("a CraftBot from before this feature asks for a restart", async () => {
  const bot = new FakeCraftBot(stateDir());
  bot.hello = { type: "init", data: {} };
  await bot.start();
  open.push(bot);
  const app = new App(bot.dir);
  await app.init();
  const { sessionId } = await app.request("session/new", { cwd: projectDir(), mcpServers: [] });
  await assert.rejects(app.request("session/prompt", { sessionId, prompt: words("Hi") }), /Restart CraftBot to finish its update/);
});

const OFF = /does not accept other apps now.*Settings > Security/;

test("a CraftBot that is closed to other apps says so, and is not started for them", async () => {
  const dir = stateDir();
  const mark = path.join(dir, "started");
  writeFileSync(path.join(dir, "app", "config", "security.json"), JSON.stringify({ level: "standard", overrides: { allow_other_apps: false } }));
  const app = new App(dir, { launch: `require("fs").writeFileSync(${JSON.stringify(mark)}, "")` });
  await app.init();
  const { sessionId } = await app.request("session/new", { cwd: projectDir(), mcpServers: [] });
  await assert.rejects(app.request("session/prompt", { sessionId, prompt: words("Hi") }), OFF);
  assert.equal(existsSync(mark), false);
  // The user turns it on: the same chat works.
  writeFileSync(path.join(dir, "app", "config", "security.json"), JSON.stringify({ level: "standard", overrides: { allow_other_apps: true } }));
  const bot = await new FakeCraftBot(dir).start();
  open.push(bot);
  const turn = app.request("session/prompt", { sessionId, prompt: words("Hi") });
  bot.settle(await until("the message", () => bot.asked("message")[0]));
  assert.deepEqual(await turn, { stopReason: "end_turn" });
});

test("closed to other apps in the middle of a message: the app is told", async () => {
  const { bot, say, message } = await chat();
  const turn = say("Go");
  await message();
  bot.hello = { type: "acp_off" };
  for (const socket of bot.sockets) socket.destroy();
  await assert.rejects(turn, OFF);
});

test("a CraftBot that cannot start is an error with its own words", async () => {
  const app = new App(stateDir(), { launch: 'console.log("\\u001b[31mNo module named x\\u001b[0m"); process.exit(1)' });
  await app.init();
  const { sessionId } = await app.request("session/new", { cwd: projectDir(), mcpServers: [] });
  await assert.rejects(app.request("session/prompt", { sessionId, prompt: words("Hi") }), /did not start\.\nNo module named x\nSee its log with: craftbot logs/);
});

test("CraftBot restarts: chats open again, and a lost message says so", async () => {
  const { app, bot, sessionId, say, message } = await chat();
  const turn = say("Go");
  const sent = await message();
  const { port } = bot;
  await bot.stop();
  await until("told", () => /not running/.test(app.text("agent_thought_chunk")));
  await bot.start(port);
  await assert.rejects(turn, /restarted, and this message was lost/);
  const again = bot.asked("session_open").at(-1);
  assert.deepEqual([again.sessionId, again.create, again.awaiting], [sessionId, false, [sent.clientId]]);
  const next = say("Again");
  bot.settle(await message(1));
  assert.deepEqual(await next, { stopReason: "end_turn" });
});

test("a message CraftBot never confirmed is sent again", async () => {
  let fail = true;
  const answers = { message: (_data, bot) => { if (!fail) return {}; fail = false; for (const socket of bot.sockets) socket.destroy(); } };
  const { app, bot, sessionId, say } = await chat({ answers });
  const turn = say("Go");
  await until("sent twice", () => bot.asked("message").length === 2);
  const [first, second] = bot.asked("message");
  assert.equal(first.clientId, second.clientId);
  // One connection again: two would show everything twice.
  await new Promise((resolve) => setTimeout(resolve, 700));
  assert.deepEqual([bot.sockets.size, bot.connections], [1, 2]);
  bot.frame("chat_message", { sessionId, style: "agent", messageId: "m", content: "Hi" });
  bot.settle(second);
  assert.deepEqual(await turn, { stopReason: "end_turn" });
  assert.equal(app.text(), "Hi");
});

test("after a restart every chat is open on the one connection", async () => {
  const { app, bot, say, message } = await chat();
  const first = say("One");
  const sent = await message();
  const other = await app.request("session/new", { cwd: projectDir(), mcpServers: [] });
  bot.answers.session_open = (data) => ({ created: false, session: { id: data.sessionId }, problems: [], commands: [], reasoning: null, todos: [], approvals: [], history: [], messages: Object.fromEntries(data.awaiting.map((id) => [id, { state: "open" }])) });
  for (const socket of bot.sockets) socket.destroy();
  const second = app.request("session/prompt", { sessionId: other.sessionId, prompt: words("Two") });
  const next = await message(1);
  await until("open again", () => bot.asked("session_open").filter((open) => open.awaiting.includes(sent.clientId)).length);
  bot.settle(next);
  bot.settle(sent);
  assert.deepEqual([await first, await second], [{ stopReason: "end_turn" }, { stopReason: "end_turn" }]);
  assert.equal(bot.connections, 2);
});

test("a connection that is lost twice does not fail the message", async () => {
  const { bot, say, message } = await chat();
  const turn = say("Go");
  const sent = await message();
  let times = 0;
  bot.answers.session_open = (data) => {
    if (++times === 1) return void [...bot.sockets].forEach((socket) => socket.destroy());
    return { created: false, session: {}, problems: [], commands: [], reasoning: null, todos: [], approvals: [], history: [], messages: Object.fromEntries(data.awaiting.map((id) => [id, { state: "open" }])) };
  };
  for (const socket of bot.sockets) socket.destroy();
  await until("open again", () => times === 2);
  await new Promise((resolve) => setTimeout(resolve, 50));
  bot.settle(sent);
  assert.deepEqual(await turn, { stopReason: "end_turn" });
});

test("a connection that is lost while the chat opens does not fail the message", async () => {
  let times = 0;
  const answers = { session_open: (data, bot) => {
    if (++times === 1) return void [...bot.sockets].forEach((socket) => socket.destroy());
    return { created: true, session: { id: data.sessionId }, problems: [], commands: [], reasoning: null, todos: [], approvals: [], messages: {}, history: [] };
  } };
  const { bot, say, message } = await chat({ answers });
  const turn = say("Go");
  bot.settle(await message());
  assert.deepEqual(await turn, { stopReason: "end_turn" });
  assert.equal(bot.asked("message").length, 1);
});

test("text with a line separator arrives and leaves whole", async () => {
  const { app, bot, sessionId, say, message } = await chat();
  const text = "one\u2028two\u2029three";
  const turn = say(text);
  const sent = await message();
  assert.equal(sent.content, text);
  bot.frame("chat_message", { sessionId, style: "agent", messageId: "m", content: text });
  bot.settle(sent);
  await turn;
  assert.equal(app.text(), text); // this app reads lines with readline
});

test("closing a chat ends its message", async () => {
  const { app, bot, sessionId, say, message } = await chat();
  const turn = say("Go");
  await message();
  await app.request("session/close", { sessionId });
  assert.deepEqual(await turn, { stopReason: "cancelled" });
  assert.equal(bot.asked("session_close").length, 1);
});

test("the app can cancel the request of a message", async () => {
  const { app, bot, say, message } = await chat();
  const id = app.next;
  const turn = say("Go");
  const sent = await message();
  app.notify("$/cancel_request", { requestId: id });
  await until("stop", () => bot.asked("session_stop").length);
  bot.settle(sent, "stopped");
  assert.deepEqual(await turn, { stopReason: "cancelled" });
});

test("stop while a form is open ends the turn, and the next one works", async () => {
  // This app leaves its form open.
  const { app, bot, sessionId, say, message } = await chat({ capabilities: { elicitation: { form: {} } } });
  const turn = say("Go");
  const sent = await message();
  bot.frame("chat_message", { sessionId, style: "agent", messageId: "q", content: "Tell me", questions: [{ question: "Color?", options: ["Red", "Blue"] }] });
  bot.settle(sent);
  await until("asked", () => app.asked.length);
  app.notify("session/cancel", { sessionId });
  assert.deepEqual(await turn, { stopReason: "cancelled" });
  const next = say("Again");
  bot.settle(await message(1));
  assert.deepEqual(await next, { stopReason: "end_turn" });
});

test("an approval that ended elsewhere is no problem of the app", async () => {
  let cancel;
  const { app, bot, sessionId, say, message } = await chat({ answer: { "session/request_permission": () => new Promise((resolve) => (cancel = resolve)) } });
  const turn = say("Go");
  const sent = await message();
  bot.frame("security_approval_request", { id: "p1", run_id: "run1", session_id: sessionId, action_display_name: "Run shell", effects: [], reason: "high_risk", reason_detail: "", inputs: {} });
  await until("asked", () => cancel);
  bot.frame("security_approval_resolved", { id: "p1", decision: "allow_once" });
  await until("told", () => app.notes.some((note) => note.method === "$/cancel_request"));
  cancel({ error: { code: -32800, message: "Cancelled" } });
  await new Promise((resolve) => setTimeout(resolve, 200));
  bot.settle(sent);
  await turn;
  assert.equal(app.text("agent_thought_chunk"), "");
});

test("the approval of a sub-agent's action has its own row", async () => {
  const { app, bot, sessionId, say, message } = await chat();
  const turn = say("Go");
  const sent = await message();
  const request = (id) => ({ id, run_id: null, session_id: sessionId, action_display_name: "Run shell", effects: ["execute"], reason: "high_risk", reason_detail: "", inputs: { command: "x" } });
  bot.frame("security_approval_request", request("p1"));
  await until("asked", () => app.asked.length === 1);
  // The reply of the chat ends while the sub-agent waits.
  bot.frame("agent_stream", { sessionId, phase: "end", keep: [] });
  bot.frame("security_approval_resolved", { id: "p1", decision: "allow_once" });
  bot.frame("security_approval_request", request("p2"));
  bot.frame("security_approval_resolved", { id: "p2", decision: "deny" });
  bot.settle(sent);
  await turn;
  assert.deepEqual(app.of("tool_call_update").map((u) => [u.toolCallId, u.status]), [["p1", "completed"], ["p2", "failed"]]);
});

test("CraftBot on this computer is never asked through a proxy", async () => {
  const proxy = "http://127.0.0.1:9";
  const { bot, say, message } = await chat({ env: { NODE_USE_ENV_PROXY: "1", HTTP_PROXY: proxy, http_proxy: proxy, NO_PROXY: "", no_proxy: "" } });
  const turn = say("Go");
  bot.settle(await message());
  assert.deepEqual(await turn, { stopReason: "end_turn" });
});

test("a message larger than CraftBot reads is refused, not sent again and again", async () => {
  const bot = await new FakeCraftBot(stateDir()).start();
  open.push(bot);
  const craftbot = new CraftBot({ stateDir: bot.dir, launcher: {} });
  await craftbot.ready();
  await assert.rejects(craftbot.request("message", { content: "x".repeat(100 * 1024 * 1024) }), { code: "too_large" });
  assert.equal(craftbot.connected, true);
  craftbot.close();
});

test("a setup that was finished while CraftBot was away counts", async () => {
  const dir = stateDir({ setUp: false });
  const bot = await new FakeCraftBot(dir, {}, { protocol: 1, version: "1.5.0", setupNeeded: true }).start();
  const craftbot = new CraftBot({ stateDir: dir, launcher: {} });
  await craftbot.ready();
  assert.equal(craftbot.setup, "needed");
  await bot.stop();
  await until("away", () => !craftbot.connected);
  writeFileSync(path.join(dir, "app", "config", "onboarding_config.json"), JSON.stringify({ hard_completed: true }));
  assert.equal(craftbot.setup, "done");
  craftbot.close();
});

test("stop works while CraftBot is away", async () => {
  const { app, bot, sessionId, say, message } = await chat();
  const turn = say("Go");
  await message();
  await bot.stop();
  await until("told", () => /not running/.test(app.text("agent_thought_chunk")));
  app.notify("session/cancel", { sessionId });
  assert.deepEqual(await turn, { stopReason: "cancelled" });
  // The work is still in CraftBot's queue: it stops there, and only it.
  bot.answers.session_open = (data) => ({ created: false, session: {}, problems: [], commands: [], reasoning: null, todos: [], approvals: [], history: [], messages: Object.fromEntries(data.awaiting.map((id) => [id, { state: "open" }])) });
  await bot.start(bot.port);
  const next = say("Something else");
  const second = await message(1);
  const order = bot.requests.map((request) => request.type).slice(-3);
  assert.deepEqual(order, ["session_open", "session_stop", "message"]);
  bot.settle(bot.asked("message")[0], "stopped");
  bot.frame("session_busy", { sessionId, state: "running" });
  bot.settle(second);
  assert.deepEqual(await next, { stopReason: "end_turn" });
  assert.equal(bot.asked("session_stop").length, 1);
});

test("the package copies the whole bridge", () => {
  const stamp = readFileSync(new URL("../../npm/scripts/stamp.mjs", import.meta.url), "utf8");
  assert.match(stamp, /"app", "ui_layer", "acp"/);
  const { files } = JSON.parse(readFileSync(new URL("../../npm/package.json", import.meta.url), "utf8"));
  assert.ok(files.includes("acp/"));
});
