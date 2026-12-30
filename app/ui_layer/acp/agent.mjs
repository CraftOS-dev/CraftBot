// CraftBot as an ACP agent: what an app asks, and what CraftBot does.
//
// An ACP chat is a normal CraftBot chat with a project folder. The bridge
// makes the id of a new chat itself, so an app that opens a tab gets its
// answer at once; CraftBot creates the chat with the first message.

import { randomUUID } from "node:crypto";
import { statSync } from "node:fs";
import path from "node:path";
import { CraftBotError, sleep } from "./craftbot.mjs";
import {
  AUTH_REQUIRED,
  INTERNAL_ERROR,
  INVALID_PARAMS,
  METHOD_NOT_FOUND,
  RESOURCE_NOT_FOUND,
  Rpc,
  RpcError,
} from "./rpc.mjs";
import { Translator, formAnswers, isoTime, questionForm, questionText, userMessage } from "./translate.mjs";

const PROTOCOL_VERSION = 1;
/** How long a new chat waits for the options of a CraftBot that runs. */
const OPTIONS_MS = 1_500;
/** How long a list of chats waits for a CraftBot that must start first. */
const LIST_MS = 60_000;
/** How long CraftBot may be away (a restart, an update) during work. */
const AWAY_MS = 5 * 60_000;
/** How often the setup is checked while the user does it in the window. */
const SETUP_CHECK_MS = 2_000;

const SETUP_TERMINAL = "setup-terminal";
const SETUP_WINDOW = "setup-window";

// CraftBot's error kinds that the user solves in the setup.
const SETUP_ERRORS = new Set(["auth", "config"]);

const APPROVAL_OPTIONS = [
  { optionId: "allow_once", name: "Allow once", kind: "allow_once" },
  { optionId: "allow_session", name: "Allow for this chat", kind: "allow_always" },
  { optionId: "deny", name: "Do not allow", kind: "reject_once" },
];

const LEVEL_NAMES = {
  provider_default: "Model default",
  off: "Off",
  minimal: "Minimal",
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "Extra high",
  max: "Maximum",
};

class Chat {
  constructor(id, { cwd, extraFolders = [], toolServers = [] }, emit) {
    this.id = id;
    this.cwd = cwd;
    this.extraFolders = extraFolders;
    this.toolServers = toolServers;
    this.view = new Translator(emit);
    this.exists = false; // in CraftBot
    this.connection = 0; // the one it is open on
    this.opening = null;
    this.turns = new Set();
    this.stopped = new Set(); // ids of messages stopped while CraftBot was away
    this.approvals = new Map(); // id -> the request that is open in the app
    this.form = null;
    this.reasoning = null; // { model, choices, current }
    this.effort = null; // picked before the chat exists
  }
}

/** One message of the user, from the app's request to its end. */
class Turn {
  constructor() {
    this.waiting = new Set(); // ids of messages CraftBot works on
    this.unconfirmed = new Set(); // those it may not have yet
    this.cancelled = false;
    this.done = new Promise((resolve, reject) => {
      this.resolve = resolve;
      this.reject = reject;
    });
    this.done.catch(() => {});
  }
}

export class Agent {
  /**
   * `craftbot`: the CraftBot of this computer. `install()`: installs it and
   * resolves to its launcher; null where this program cannot do that.
   */
  constructor({ craftbot, version, input, output, install = null }) {
    this.craftbot = craftbot;
    this.version = version;
    this.install = install;
    this.installing = null;
    this.chats = new Map();
    this.client = {};
    this.appName = "";
    this.rpc = new Rpc(input, output, (method, params, context) => this.#call(method, params, context));
    craftbot.on("frame", (frame) => this.#frame(frame));
    craftbot.on("down", () => void this.#away());
  }

  get closed() {
    return this.rpc.closed;
  }

  async #call(method, params, context) {
    const handler = METHODS[method];
    if (!handler) throw new RpcError(METHOD_NOT_FOUND, `CraftBot does not support ${method}`);
    try {
      return await handler.call(this, params, context);
    } catch (error) {
      if (!(error instanceof CraftBotError)) throw error;
      const codes = { setup: AUTH_REQUIRED, session_unknown: RESOURCE_NOT_FOUND, other_folder: INVALID_PARAMS, project_folder: INVALID_PARAMS, too_large: INVALID_PARAMS };
      throw new RpcError(codes[error.code] ?? INTERNAL_ERROR, error.message);
    }
  }

  #update(chat, update) {
    this.rpc.notify("session/update", { sessionId: chat.id, update });
  }

  /** Something the user should know that is not part of the conversation. */
  #tell(chat, text, severity = "info") {
    if (this.client.session?.notices) {
      const [title, ...rest] = text.split("\n");
      this.#update(chat, {
        sessionUpdate: "notice",
        severity,
        title,
        ...(rest.length ? { description: rest.join("\n") } : {}),
      });
    } else {
      this.#update(chat, {
        sessionUpdate: "agent_thought_chunk",
        messageId: randomUUID(),
        content: { type: "text", text: `${text}\n` },
      });
    }
  }

  // ── start and setup ──

  initialize({ clientCapabilities, clientInfo }) {
    this.client = clientCapabilities ?? {};
    this.appName = clientInfo?.title || clientInfo?.name || "";
    const setup = this.craftbot.setup === "missing"
      ? "Installs CraftBot on this computer and sets it up."
      : "Sets up CraftBot: the AI model and your profile.";
    return {
      protocolVersion: PROTOCOL_VERSION,
      agentInfo: { name: "craftbot", title: "CraftBot", version: this.version },
      agentCapabilities: {
        loadSession: true,
        promptCapabilities: { image: true, audio: false, embeddedContext: true },
        mcpCapabilities: { http: true, sse: false },
        sessionCapabilities: { list: {}, resume: {}, close: {}, additionalDirectories: {} },
        auth: { status: {} },
      },
      authMethods: [
        ...(this.client.auth?.terminal
          ? [{ id: SETUP_TERMINAL, name: "Set up CraftBot in a terminal", description: setup, type: "terminal", args: ["--setup"] }]
          : []),
        { id: SETUP_WINDOW, name: "Set up CraftBot", description: `${setup} Opens CraftBot.` },
      ],
    };
  }

  async #needSetup() {
    if (this.craftbot.setup === "needed") await this.craftbot.refresh();
    const state = this.craftbot.setup;
    if (state === "done") return;
    throw new RpcError(
      AUTH_REQUIRED,
      state === "missing" ? this.craftbot.missing : "CraftBot is not set up yet.",
    );
  }

  async authStatus() {
    return { state: this.craftbot.setup === "done" ? "authenticated" : "unauthenticated" };
  }

  /** Set up CraftBot in its own window, and wait until the user is done. */
  async authenticate({ methodId }, context) {
    if (methodId !== SETUP_WINDOW) throw new RpcError(INVALID_PARAMS, `Unknown sign-in method: ${methodId}`);
    let cancelled = false;
    context.onCancel(() => (cancelled = true));
    if (!this.craftbot.installed) {
      if (!this.install) throw new RpcError(INTERNAL_ERROR, this.craftbot.missing);
      this.installing ??= this.install().finally(() => {
        this.installing = null;
      });
      this.craftbot.launcher = await this.installing;
    }
    const { code, output } = await this.craftbot.run(["open"]);
    if (code !== 0) throw new RpcError(INTERNAL_ERROR, `CraftBot could not be opened.\n${output.slice(-500)}`);
    await this.craftbot.ready();
    while (!cancelled) {
      await this.craftbot.refresh();
      if (this.craftbot.setup === "done") {
        this.rpc.notify("auth/status_update", await this.authStatus());
        return {};
      }
      await sleep(SETUP_CHECK_MS);
    }
    throw new RpcError(INTERNAL_ERROR, "The setup was cancelled.");
  }

  // ── chats ──

  #folders({ cwd, additionalDirectories, mcpServers }) {
    if (typeof cwd !== "string" || !path.isAbsolute(cwd)) {
      throw new RpcError(INVALID_PARAMS, `The project folder must be a full path: ${cwd}`);
    }
    for (const folder of [cwd, ...(additionalDirectories ?? [])]) {
      if (!statSync(folder, { throwIfNoEntry: false })?.isDirectory()) {
        throw new RpcError(INVALID_PARAMS, `The project folder does not exist: ${folder}`);
      }
    }
    return { cwd, extraFolders: additionalDirectories ?? [], toolServers: (mcpServers ?? []).map(toolServer) };
  }

  #newChat(id, folders) {
    const before = this.chats.get(id);
    if (before) this.#leave(before); // opened again while it is open
    const chat = new Chat(id, folders, (update) => this.#update(chat, update));
    this.chats.set(id, chat);
    return chat;
  }

  async newSession(params) {
    const folders = this.#folders(params);
    await this.#needSetup();
    const chat = this.#newChat(randomUUID(), folders);
    // A CraftBot that runs answers in a moment. One that must start first does
    // so while the user writes, and its options follow.
    const options = this.craftbot
      .ready()
      .then(() => this.craftbot.request("options"))
      .catch(() => null); // the first message reports it
    let answered = false;
    options.then((known) => {
      if (!known || !answered) return;
      this.#commands(chat, known.commands);
      this.#options(chat, known.reasoning);
    });
    const known = await Promise.race([options, sleep(OPTIONS_MS)]);
    answered = true;
    if (known) {
      this.#later(() => this.#commands(chat, known.commands));
      chat.reasoning = known.reasoning;
    }
    return { sessionId: chat.id, ...configOf(chat) };
  }

  /** After the answer to the request that is being handled. */
  #later(call) {
    setImmediate(call);
  }

  async #openAgain(params, history) {
    const folders = this.#folders(params);
    await this.#needSetup();
    const chat = this.#newChat(params.sessionId, folders);
    try {
      await this.craftbot.ready();
      await this.#open(chat, { create: false, history });
    } catch (error) {
      this.chats.delete(chat.id);
      throw error;
    }
    return configOf(chat);
  }

  loadSession(params) {
    return this.#openAgain(params, true);
  }

  resumeSession(params) {
    return this.#openAgain(params, false);
  }

  /** Open the chat in CraftBot, or create it there. */
  async #open(chat, options) {
    chat.opening ??= this.#openNow(chat, options).finally(() => {
      chat.opening = null;
    });
    return chat.opening;
  }

  /** Ask CraftBot something about a chat, opened again if it was away. */
  async #about(chat, type, data = {}) {
    await this.#opened(chat);
    return this.craftbot.request(type, { sessionId: chat.id, ...data });
  }

  /** The chat is open on the connection of now. When CraftBot goes away while
   *  it opens, it opens again. */
  async #opened(chat) {
    for (;;) {
      try {
        await this.craftbot.ready();
        if (chat.connection !== this.craftbot.connection) await this.#open(chat, { create: !chat.exists });
        return;
      } catch (error) {
        if (error.code !== "lost") throw error;
      }
    }
  }

  async #openNow(chat, { create, history = false }) {
    const { connection } = this.craftbot;
    const awaiting = [...chat.stopped, ...[...chat.turns].flatMap((turn) => [...turn.waiting])];
    const opened = await this.craftbot.request("session_open", {
      sessionId: chat.id,
      cwd: chat.cwd,
      extraFolders: chat.extraFolders,
      toolServers: chat.toolServers,
      app: this.appName,
      create,
      history,
      awaiting,
      ...(chat.effort ? { reasoningEffort: chat.effort } : {}),
    });
    chat.exists = true;
    chat.connection = connection;
    chat.effort = null;
    for (const frame of opened.history ?? []) chat.view.frame(frame, { replay: true });
    if (opened.todos?.length) chat.view.plan(opened.todos);
    for (const problem of opened.problems ?? []) this.#tell(chat, problem, "warning");
    this.#later(() => this.#commands(chat, opened.commands));
    this.#options(chat, opened.reasoning);
    for (const approval of opened.approvals ?? []) this.#approval(chat, approval);
    // Messages this app waited for while CraftBot was away.
    for (const [id, { state, error }] of Object.entries(opened.messages ?? {})) {
      if (state === "open") {
        for (const turn of chat.turns) turn.unconfirmed.delete(id); // CraftBot has it
        continue;
      }
      if (state === "unknown" && [...chat.turns].some((turn) => turn.unconfirmed.has(id))) continue;
      this.#settled(chat, {
        clientId: id,
        outcome: state === "unknown" ? "failed" : state,
        error: state === "unknown" ? { message: "CraftBot restarted, and this message was lost. Send it again." } : error,
      });
    }
    // Before anything new is sent to the chat: it must not be stopped too.
    const clientIds = stopWanted(chat);
    if (clientIds.length) {
      await this.craftbot.request("session_stop", { sessionId: chat.id, clientIds }).catch((error) => {
        if (error.code === "lost") throw error; // else the chat is open all the same
      });
    }
    return opened;
  }

  async listSessions({ cwd }) {
    if (this.craftbot.setup !== "done") return { sessions: [] };
    let timer;
    const late = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new CraftBotError("CraftBot is still starting. Try again in a moment.")), LIST_MS);
    });
    await Promise.race([this.craftbot.ready(), late]).finally(() => clearTimeout(timer));
    const { sessions } = await this.craftbot.request("session_list", { cwd });
    return {
      sessions: sessions.map((s) => ({
        sessionId: s.id,
        cwd: s.cwd,
        title: s.title,
        updatedAt: isoTime(s.lastActiveAt),
        ...(s.extraFolders.length ? { additionalDirectories: s.extraFolders } : {}),
      })),
    };
  }

  /** End what the app has open in a chat: nothing more reaches it there. */
  #leave(chat) {
    for (const turn of chat.turns) turn.resolve({ stopReason: "cancelled" });
    for (const { asked } of chat.approvals.values()) asked.cancel();
    chat.approvals.clear();
    chat.form?.cancel();
    chat.form = null;
  }

  async closeSession({ sessionId }) {
    const chat = this.chats.get(sessionId);
    if (!chat) return {};
    await this.cancel({ sessionId });
    if (chat.exists && this.craftbot.connected) {
      await this.craftbot.request("session_close", { sessionId }).catch(() => {});
    }
    this.chats.delete(sessionId);
    this.#leave(chat);
    return {};
  }

  // ── options and commands ──

  #commands(chat, commands) {
    this.#update(chat, {
      sessionUpdate: "available_commands_update",
      availableCommands: (commands ?? []).map(({ name, description, hint }) => ({
        name,
        description: description || name,
        ...(hint ? { input: { hint } } : {}),
      })),
    });
  }

  #options(chat, reasoning) {
    const before = JSON.stringify(configOf(chat));
    chat.reasoning = reasoning ?? chat.reasoning;
    const now = configOf(chat);
    if (now.configOptions && JSON.stringify(now) !== before) {
      this.#update(chat, { sessionUpdate: "config_option_update", ...now });
    }
  }

  async setOption({ sessionId, configId, value }) {
    const chat = this.#chat(sessionId);
    if (configId === "reasoning") {
      if (!chat.reasoning?.choices.includes(value)) {
        throw new RpcError(INVALID_PARAMS, `Unknown reasoning level: ${value}`);
      }
      if (chat.exists) {
        const { reasoning } = await this.#about(chat, "session_reasoning_set", { effort: value });
        chat.reasoning = reasoning;
      } else {
        chat.effort = value;
        chat.reasoning = { ...chat.reasoning, current: value };
      }
    } else if (configId !== "model" || value !== chat.reasoning?.model) {
      throw new RpcError(INVALID_PARAMS, "This cannot be changed here. The model of CraftBot is for all chats: change it in CraftBot, in Settings.");
    }
    return configOf(chat);
  }

  #chat(sessionId) {
    const chat = this.chats.get(sessionId);
    if (!chat) throw new RpcError(RESOURCE_NOT_FOUND, "This chat is not open.");
    return chat;
  }

  // ── messages ──

  async prompt({ sessionId, prompt }, context) {
    const chat = this.#chat(sessionId);
    const message = userMessage(prompt);
    if (!message.content && !message.attachments.length) return { stopReason: "end_turn" };
    const turn = new Turn();
    chat.turns.add(turn);
    chat.view.stopping = false;
    context.onCancel(() => void this.cancel({ sessionId }));
    try {
      this.#deliver(chat, turn, message).catch((error) => turn.reject(error));
      return await turn.done;
    } finally {
      chat.turns.delete(turn);
    }
  }

  async #deliver(chat, turn, message) {
    await this.#needSetup();
    if (!this.craftbot.connected) {
      const slow = setTimeout(() => this.#tell(chat, "CraftBot is starting."), 1_000);
      await this.craftbot.ready().finally(() => clearTimeout(slow));
    }
    if (turn.cancelled) return;
    await this.#opened(chat);
    if (turn.cancelled) return;
    await this.#hand(chat, turn, "message", message);
  }

  /** Hand CraftBot a message of the user. When it goes away before it
   *  confirms the message, it gets it again: opening the chat has told by
   *  then whether it had arrived after all (`turn.waiting`). */
  async #hand(chat, turn, type, data) {
    const id = randomUUID();
    chat.view.own.add(id);
    turn.waiting.add(id);
    turn.unconfirmed.add(id);
    try {
      while (turn.unconfirmed.has(id) && turn.waiting.has(id) && !turn.cancelled) {
        try {
          await this.#about(chat, type, { clientId: id, ...data });
          return;
        } catch (error) {
          if (error.code !== "lost") throw error;
        }
      }
    } finally {
      turn.unconfirmed.delete(id);
    }
  }

  async cancel({ sessionId }) {
    const chat = this.chats.get(sessionId);
    if (!chat) return;
    chat.view.stopping = chat.turns.size > 0;
    let running = false;
    for (const turn of chat.turns) {
      turn.cancelled = true;
      // The turn ends when the work really has. While CraftBot is away it ends
      // now, and the work when CraftBot is back.
      if (turn.waiting.size && this.craftbot.connected) {
        running = true;
        continue;
      }
      for (const id of turn.waiting) chat.stopped.add(id);
      turn.resolve({ stopReason: "cancelled" });
    }
    chat.form?.cancel();
    chat.form = null;
    if (running) await this.#stop(chat);
  }

  async #stop(chat) {
    try {
      await this.#about(chat, "session_stop", { clientIds: stopWanted(chat) });
    } catch {
      // The connection was lost: opening the chat again stops it.
    }
  }

  /** A message ended in CraftBot. */
  #settled(chat, { clientId, outcome, error }) {
    chat.stopped.delete(clientId);
    const turn = [...chat.turns].find((t) => t.waiting.has(clientId));
    if (!turn) return chat.view.flushError();
    turn.waiting.delete(clientId);
    if (outcome === "failed" && !turn.cancelled) {
      chat.view.dropError();
      const setup = SETUP_ERRORS.has(error?.category);
      turn.reject(new RpcError(setup ? AUTH_REQUIRED : INTERNAL_ERROR, error?.message ?? "CraftBot could not do this."));
      return;
    }
    chat.view.flushError();
    if (outcome === "stopped" || turn.cancelled) return turn.resolve({ stopReason: "cancelled" });
    // A question is open: the turn goes on with its answer.
    if (chat.form || turn.waiting.size) return;
    turn.resolve({ stopReason: "end_turn" });
  }

  // ── questions and approvals ──

  /** Ask the user CraftBot's questions in a form of the app. */
  async #ask(chat, message) {
    const turn = [...chat.turns].at(-1);
    if (!turn || !this.client.elicitation?.form) {
      this.#update(chat, {
        sessionUpdate: "agent_message_chunk",
        messageId: `${message.messageId}:questions`,
        content: { type: "text", text: `\n\n${questionText(message.questions)}` },
      });
      return;
    }
    const form = this.rpc.request("elicitation/create", {
      sessionId: chat.id,
      mode: "form",
      ...questionForm(message),
    });
    form.messageId = message.messageId;
    chat.form = form;
    let answer = null;
    try {
      answer = await form;
    } catch {
      // The app could not show it: the user can still answer in CraftBot.
    }
    if (chat.form !== form) return; // answered in CraftBot meanwhile
    chat.form = null;
    if (answer?.action === "accept" || answer?.action === "decline") {
      const answers = formAnswers(message.questions, answer.action === "accept" ? answer.content : null);
      this.#hand(chat, turn, "question_response", { messageId: message.messageId, answers }).catch((error) =>
        turn.reject(error),
      );
    } else if (!turn.waiting.size) {
      turn.resolve({ stopReason: turn.cancelled ? "cancelled" : "end_turn" });
    }
  }

  /** The questions were answered or closed in a CraftBot window. */
  #answered(chat, messageId) {
    const form = chat.form;
    if (form?.messageId !== messageId) return;
    chat.form = null;
    form.cancel();
    for (const turn of chat.turns) {
      if (!turn.waiting.size) turn.resolve({ stopReason: "end_turn" });
    }
  }

  async #approval(chat, request) {
    if (chat.approvals.has(request.id)) return;
    // The action of a sub-agent has no row in the chat: it gets its own.
    const row = request.run_id || request.id;
    const title = approvalTitle(request);
    chat.view.waiting(row, title);
    const asked = this.rpc.request("session/request_permission", {
      sessionId: chat.id,
      toolCall: {
        toolCallId: row,
        title,
        status: "pending",
        kind: request.effects.includes("execute") ? "execute" : request.effects.includes("write_files") ? "edit" : "other",
        rawInput: request.inputs,
        content: [{ type: "content", content: { type: "text", text: approvalText(request) } }],
      },
      options: APPROVAL_OPTIONS,
    });
    chat.approvals.set(request.id, { asked, row, own: !request.run_id });
    let decision;
    try {
      const { outcome } = await asked;
      if (outcome?.outcome === "selected") decision = outcome.optionId;
    } catch {
      if (chat.approvals.get(request.id)?.asked !== asked) return; // it ended meanwhile
      this.#tell(chat, "This app cannot ask you. Answer the request in CraftBot.", "warning");
      return;
    }
    // Ended meanwhile, or the turn was cancelled: there is nothing to answer.
    if (!chat.approvals.has(request.id) || !APPROVAL_OPTIONS.some((o) => o.optionId === decision)) return;
    await this.craftbot
      .request("security_approval_response", { sessionId: chat.id, id: request.id, decision })
      .catch(() => {});
  }

  /** An approval ended, here or in a CraftBot window, or its time ran out. */
  #approvalEnded(chat, { id, decision }) {
    const open = chat.approvals.get(id);
    if (!open) return;
    chat.approvals.delete(id);
    open.asked.cancel();
    const allowed = decision === "allow_once" || decision === "allow_session";
    chat.view.answered(open.row, { allowed, own: open.own });
  }

  // ── frames from CraftBot ──

  #frame(frame) {
    const { type, data = {} } = frame;
    if (type === "security_approval_resolved") {
      for (const chat of this.chats.values()) this.#approvalEnded(chat, data);
      return;
    }
    const chat = this.chats.get(data.sessionId ?? data.session_id ?? data.session?.id);
    if (!chat) return;
    chat.view.frame(frame);
    switch (type) {
      case "message_settled":
        return this.#settled(chat, data);
      case "security_approval_request":
        return void this.#approval(chat, data);
      case "question_answered":
        return this.#answered(chat, data.messageId);
      case "chat_message":
        if (data.questions?.length && !data.questionResponse) void this.#ask(chat, data);
        return;
      case "session_updated": {
        const effort = data.session.reasoningEffort;
        if (effort && chat.reasoning) this.#options(chat, { ...chat.reasoning, current: effort });
        return;
      }
      case "session_busy":
        // The user stopped a message that CraftBot had not read yet.
        if (data.state === "running" && stopWanted(chat).length) void this.#stop(chat);
        return;
      case "session_deleted":
        chat.exists = false;
        this.chats.delete(chat.id);
        for (const turn of chat.turns) turn.reject(new RpcError(RESOURCE_NOT_FOUND, "This chat was deleted in CraftBot."));
        return;
    }
  }

  /** The connection was lost: CraftBot restarts, updates, or was stopped. */
  async #away() {
    const open = [...this.chats.values()].filter((chat) => chat.exists);
    for (const chat of open) {
      for (const { asked } of chat.approvals.values()) asked.cancel();
      chat.approvals.clear();
      if (chat.turns.size) this.#tell(chat, "CraftBot is not running. The work goes on when it is back.", "warning");
    }
    let back = false;
    let why = "CraftBot was stopped.";
    try {
      back = await this.craftbot.reconnect(AWAY_MS);
    } catch (error) {
      why = error.message;
    }
    for (const chat of open) {
      // Closed in the app meanwhile: only its work is stopped.
      if (this.chats.get(chat.id) !== chat && !chat.stopped.size) continue;
      try {
        if (!back) throw new CraftBotError(why);
        if (chat.connection !== this.craftbot.connection) await this.#open(chat, { create: false });
      } catch (error) {
        if (error.code === "lost") return; // away again: its next "down" goes on
        for (const turn of chat.turns) turn.reject(new RpcError(INTERNAL_ERROR, error.message));
      }
    }
  }
}

const METHODS = {
  initialize: Agent.prototype.initialize,
  authenticate: Agent.prototype.authenticate,
  "auth/status": Agent.prototype.authStatus,
  "session/new": Agent.prototype.newSession,
  "session/load": Agent.prototype.loadSession,
  "session/resume": Agent.prototype.resumeSession,
  "session/list": Agent.prototype.listSessions,
  "session/close": Agent.prototype.closeSession,
  "session/prompt": Agent.prototype.prompt,
  "session/cancel": Agent.prototype.cancel,
  "session/set_config_option": Agent.prototype.setOption,
};

/** Ids of the messages the user stopped that have not ended in CraftBot. */
function stopWanted(chat) {
  return [...chat.stopped, ...[...chat.turns].flatMap((turn) => (turn.cancelled ? [...turn.waiting] : []))];
}

/** The pickers of a chat: the reasoning level, and the model that is used. */
function configOf(chat) {
  const { model, choices, current } = chat.reasoning ?? {};
  const options = [];
  if (model) {
    options.push({
      id: "model",
      name: "Model",
      description: "The model of CraftBot is for all chats. Change it in CraftBot, in Settings.",
      category: "model",
      type: "select",
      currentValue: model,
      options: [{ value: model, name: model }],
    });
  }
  if (choices?.length && current) {
    options.push({
      id: "reasoning",
      name: "Reasoning",
      category: "thought_level",
      type: "select",
      currentValue: current,
      options: choices.map((value) => ({ value, name: LEVEL_NAMES[value] ?? value })),
    });
  }
  return options.length ? { configOptions: options } : {};
}

/** A tool server of the app, as CraftBot's settings describe one. */
function toolServer(server) {
  const pairs = (list) => Object.fromEntries((list ?? []).map(({ name, value }) => [name, value]));
  if (server.type === "http" || server.type === "sse") {
    return { name: server.name, transport: server.type, url: server.url, headers: pairs(server.headers) };
  }
  return { name: server.name, transport: "stdio", command: server.command, args: server.args ?? [], env: pairs(server.env) };
}

function approvalTitle(request) {
  const command = request.inputs?.command ?? request.inputs?.script;
  if (typeof command === "string") return command;
  const file = request.inputs?.file_path;
  return typeof file === "string" ? `${request.action_display_name}: ${file}` : request.action_display_name;
}

const EFFECT_WORDS = {
  execute: "runs a command",
  write_files: "changes files",
  send_external: "sends something out",
  change_agent: "changes CraftBot itself",
  use_credentials: "uses a saved login",
};

/** Why CraftBot asks, and what exactly it wants to do. */
function approvalText(request) {
  let why;
  if (request.reason === "risky_command") why = `This command can be risky: ${request.reason_detail}`;
  else if (request.reason === "untrusted_content") {
    why = `CraftBot read content from outside before this: ${request.reason_detail || "a web page or a message"}`;
  } else {
    const effects = request.effects.map((e) => EFFECT_WORDS[e]).filter(Boolean);
    why = effects.length ? `This action ${effects.join(" and ")}.` : "This action needs your approval.";
  }
  const inputs = Object.entries(request.inputs ?? {}).map(
    ([name, value]) => `${name}: ${typeof value === "string" ? value : JSON.stringify(value)}`,
  );
  return [why, inputs.join("\n")].filter(Boolean).join("\n\n");
}
