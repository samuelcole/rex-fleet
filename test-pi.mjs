// SPDX-License-Identifier: Apache-2.0
import assert from "node:assert/strict";
import net from "node:net";
import os from "node:os";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import fleet from "./pi-fleet.ts";

test("Pi bridge delivers mail once, between steps or when idle", async t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "fleet-"));
  const address = path.join(dir, "socket");
  const sid = "pi_example";
  Object.assign(process.env, {
    REX_FLEET: "trial", REX_FLEET_PI_SESSION: sid, REX_FLEET_SOCKET: address,
    REX_FLEET_ROLE: "coordinator",
  });
  const handlers = {};
  const sent = [];
  const commands = [];
  let held = [];
  let idle = false;
  const ctx = {
    ui: { setStatus() {} },
    isIdle: () => idle, hasPendingMessages: () => false,
    sessionManager: {
      getSessionId: () => "example",
    },
  };
  fleet({
    on: (event, fn) => { handlers[event] = fn; },
    sendMessage: (...args) => sent.push(args),
    exec: async (command, args) => {
      commands.push(args.slice(1));
      return { code: 0, stdout: JSON.stringify(held) };
    },
  });
  t.after(() => {
    handlers.session_shutdown();
    fs.rmSync(dir, { recursive: true, force: true });
  });
  await handlers.session_start({}, ctx);
  const { systemPrompt } = handlers.before_agent_start({ systemPrompt: "" });
  assert.match(systemPrompt, /all open questions together/);
  assert.match(systemPrompt, /partial answer.*restart at 1/);
  assert.match(systemPrompt, /\*\*✅ Nothing needed from you\*\*/);
  assert.match(systemPrompt, /A worker's script that reports progress mails its own ticket/);
  assert.match(systemPrompt, /above those, put the line that the workers command prints.*wait TICKET REASON/);
  assert.match(systemPrompt, /At your computer.*From your phone/);
  assert.match(systemPrompt, /manager checklist that status names.*Only the person can park or abandon/);
  assert.match(systemPrompt, /never --auto.*merge queue/);
  assert.match(systemPrompt, /send fleet:NAME.*never an order.*or an approval.*Keep private project details.*Tell the person what you sent and received/);
  function request(action, params = {}) {
    return new Promise((resolve, reject) => {
      const socket = net.connect(address);
      let response = "";
      socket.on("error", reject);
      socket.on("data", data => { response += data; });
      socket.on("end", () => resolve(JSON.parse(response)));
      socket.write(JSON.stringify({ fleet: "trial", sid, action, ...params }) + "\n");
    });
  }
  assert.match((await request("status", { fleet: "other" })).error, /mismatch/);
  assert.match((await request("close")).error, /busy/);
  assert.match((await request("switch")).error, /busy/);
  const send = mail => request("notice", {
    notice: { id: `mail${mail}`, text: `Read ${mail}`, metadata: { mail } },
  });
  const tick = () => t.mock.timers.tick(5000);
  t.mock.timers.enable({ apis: ["setInterval", "Date"] });
  // Mail read while busy never wakes Pi, even if its notice arrives late.
  await send(1);
  await request("read", { mail: 1 });
  await request("read", { mail: 2 });
  await send(2);
  idle = true;
  tick();
  assert.equal(sent.length, 0);
  // The rest arrive together, once, when Pi is idle.
  idle = false;
  await send(3);
  await send(3);
  await send(4);
  tick();
  assert.equal(sent.length, 0);
  idle = true;
  tick();
  tick();
  assert.equal(sent.length, 1);
  assert.equal(sent[0][0].content, "Read 3\n\nRead 4");
  await send(5);
  assert.equal(sent.length, 1);
  tick();
  assert.equal(sent.length, 2);
  assert.equal(sent[0][0].customType, "rex-fleet");
  assert.deepEqual(sent[0][1], { triggerTurn: true, deliverAs: "followUp" });
  // Busy: unread mail joins the next model call, once. Read mail doesn't.
  const step = (over = {}) => handlers.turn_end({ outcome: "completed", toolResults: [{}], entries: ["earlier"], ...over });
  const reply = stopReason => handlers.message_end({ message: { role: "assistant", stopReason } });
  idle = false;
  await send(6);
  await send(7);
  await request("read", { mail: 6 });
  assert.equal(step({ toolResults: [] }), undefined);
  assert.equal(step({ outcome: "aborted" }), undefined);
  const { entries } = step();
  assert.equal(entries[0], "earlier");
  assert.equal(entries[1].type, "custom_message");
  assert.equal(entries[1].content, "Read 7");
  assert.equal(step(), undefined);
  reply("toolUse");
  idle = true;
  tick();
  assert.equal(sent.length, 2);
  // The run stopped before the model answered: once idle, send it again,
  // unless it has been read.
  idle = false;
  await send(8);
  await send(9);
  step();
  reply("aborted");
  await request("read", { mail: 9 });
  idle = true;
  assert.match((await request("close")).error, /busy/);
  tick();
  assert.equal((await request("status")).result.idle, true);
  tick();
  assert.equal(sent.length, 3);
  assert.equal(sent[2][0].content, "Read 8");
  // Compaction can summarize a notice away before the model answers it.
  idle = false;
  await send(10);
  step();
  handlers.session_compact();
  reply("toolUse");
  assert.equal(step().entries[1].content, "Read 10");
  reply("length");
  assert.equal(step(), undefined);
  reply("stop");
  idle = true;
  tick();
  assert.equal(sent.length, 3);
  // A retry works until the mail is read.
  await send(10);
  tick();
  assert.equal(sent.length, 4);
  await request("read", { mail: 10 });
  await send(10);
  tick();
  assert.equal(sent.length, 4);
  // A burst to an idle Pi starts one run, with one notice for mail of one kind.
  const from = (mail, description, rest) => request("notice", {
    notice: { id: `mail${mail}`, description, text: `Notice: ${description}. ${rest}`, metadata: { mail } },
  });
  await from(11, "Agent mail #11 from app-1", "Read it.");
  t.mock.timers.tick(4500);
  await from(12, "Agent mail #12 from app-2", "Read it.");
  t.mock.timers.tick(4500);
  await from(13, "Ticket assignment #13", "Start.");
  assert.equal(sent.length, 4);
  assert.match((await request("close")).error, /busy/);
  tick();
  assert.equal(sent.length, 5);
  assert.equal(sent[4][0].content,
    "Notice: Agent mail #11 from app-1; Agent mail #12 from app-2. Read it.\n\nNotice: Ticket assignment #13. Start.");
  assert.deepEqual(sent[4][0].details.notices.map(n => n.metadata.mail), [11, 12, 13]);
  // Mail that keeps coming can't hold it back for more than 30 seconds.
  for (let mail = 20; mail < 30; mail++) {
    await send(mail);
    t.mock.timers.tick(4000);
  }
  assert.equal(sent.length, 6);
  // Nor does mail that was read before the quiet moment start a run.
  tick();
  assert.equal(sent.length, 7);
  await send(40);
  await request("read", { mail: 40 });
  tick();
  assert.equal(sent.length, 7);

  // Later mail starts no run and doesn't keep Pi busy.
  const later = (mail, due = 1_800_000) => ({
    id: `mail${mail}`, text: `Later ${mail}`, metadata: { mail, later: due / 1000 },
  });
  await request("notice", { notice: later(50) });
  tick();
  assert.equal(sent.length, 7);
  assert.equal((await request("status")).result.idle, true);
  // A run started by a person gets it.
  const start = () => handlers.before_agent_start({ systemPrompt: "" });
  assert.equal(start().message.content, "Later 50");
  assert.equal(start().message, undefined);
  // If that run stops before answering, it waits again without waking Pi.
  reply("aborted");
  tick();
  assert.equal(sent.length, 7);
  assert.equal(start().message.content, "Later 50");
  reply("stop");
  // So does a run that is already going, and one that other mail starts.
  idle = false;
  await request("notice", { notice: later(51) });
  assert.equal(step().entries[1].content, "Later 51");
  reply("stop");
  await request("notice", { notice: later(52) });
  await send(53);
  idle = true;
  tick();
  assert.equal(sent.length, 8);
  assert.equal(sent[7][0].content, "Later 52\n\nRead 53");
  reply("stop");
  // Newer mail joins the first wake without extending its deadline.
  await request("notice", { notice: later(54, Date.now() + 300_000) });
  t.mock.timers.tick(240_000);
  await request("notice", { notice: later(56, Date.now() + 300_000) });
  t.mock.timers.tick(59_000);
  assert.equal(sent.length, 8);
  t.mock.timers.tick(6_000); // deadline plus quiet interval
  assert.equal(sent.length, 9);
  assert.equal(sent[8][0].content, "Later 54\n\nLater 56");
  t.mock.timers.tick(300_000);
  assert.equal(sent.length, 9);
  reply("stop");
  // A reopened session gets back what it was holding.
  assert.deepEqual(commands[0], ["--fleet", "trial", "held"]);
  held = [later(55, Date.now() + 1_800_000)];
  handlers.session_shutdown();
  process.env.REX_FLEET_ROLE = "worker";
  await handlers.session_start({}, ctx);
  const worker = handlers.before_agent_start({ systemPrompt: "" }).systemPrompt;
  assert.match(worker, /never --auto.*merge queue/);
  assert.match(worker, /Only the person can park or abandon.*failed, not run and skipped/);
  assert.doesNotMatch(worker, /fleet:NAME/);
  assert.match(worker, /A merge relay never covers a production change/);
  tick();
  assert.equal(sent.length, 9);
  assert.equal(start().message.content, "Later 55");
  // A shift withdraws a reminder, but undo can deliver the same unread mail.
  await request("withdraw", { mail: 55 });
  reply("aborted");
  assert.equal(start().message, undefined);
  await request("notice", { notice: held[0] });
  assert.equal(start().message.content, "Later 55");
});

test("Pi saves the model chosen in its tab", async t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "fleet-"));
  const address = path.join(dir, "socket");
  Object.assign(process.env, {
    REX_FLEET: "trial", REX_FLEET_PI_SESSION: "pi_example", REX_FLEET_SOCKET: address,
    REX_FLEET_ROLE: "coordinator",
  });
  const saves = [], warnings = [];
  let sessionId = "example";
  const ctx = {
    ui: { setStatus() {}, notify: text => warnings.push(text) },
    isIdle: () => true, hasPendingMessages: () => false,
    sessionManager: { getSessionId: () => sessionId },
    model: { provider: "p", id: "old" },
    modelRegistry: { find: (provider, id) => ({ provider, id }) },
  };
  function open() {
    const handlers = {};
    // Pi waits for these handlers before setModel returns.
    const select = async model => {
      ctx.model = model;
      await handlers.model_select?.({ model, source: "set" }, ctx);
      return true;
    };
    fleet({
      on: (event, fn) => { handlers[event] = fn; },
      setModel: select,
      exec: (_, args) => args.at(-1) === "held"
        ? Promise.resolve({ code: 0, stdout: "[]" })
        : new Promise(done => saves.push({ args: args.slice(1), done: code => done({ code, stdout: "" }) })),
    });
    return { handlers, select };
  }
  const request = (action, params = {}) => new Promise((resolve, reject) => {
    const socket = net.connect(address);
    let response = "";
    socket.on("error", reject);
    socket.on("data", data => { response += data; });
    socket.on("end", () => resolve(JSON.parse(response)));
    socket.write(JSON.stringify({ fleet: "trial", sid: "pi_example", action, ...params }) + "\n");
  });
  let handlers, select;
  t.after(async () => {
    saves.forEach(save => save.done(0));
    await handlers.session_shutdown(); // An open server would keep node running.
    fs.rmSync(dir, { recursive: true, force: true });
  });

  // Starting may fall back to another model for now. Nobody chose that one.
  ({ handlers, select } = open());
  await handlers.session_start({ reason: "startup" }, ctx);
  assert.equal(saves.length, 0);
  // Saving needs Fleet's lock, which switch and close hold, so don't wait for it.
  await select({ provider: "p", id: "new" });
  assert.deepEqual(saves[0].args, ["--fleet", "trial", "save-model"]);
  assert.equal((await request("status")).result.model, "p/new");
  assert.match((await request("close")).error, /busy/);
  // Closing the tab right after /model still saves it, while Pi can answer.
  let closed = false;
  const closing = handlers.session_shutdown().then(() => { closed = true; });
  assert.equal((await request("status")).result.model, "p/new");
  assert.equal(closed, false);
  saves[0].done(0);
  await closing;

  // A tab opened before this existed catches up on /reload.
  ({ handlers, select } = open());
  await handlers.session_start({ reason: "reload" }, ctx);
  assert.equal(saves.length, 2);
  saves[1].done(1);
  await new Promise(setImmediate);
  assert.match(warnings.pop(), /model/);
  // Fleet's own switch saves the model itself.
  assert.equal((await request("switch", { model: "p/other" })).result, "p/other");
  assert.equal(saves.length, 2);
  await handlers.session_shutdown();

  // Another session opened in this tab isn't Fleet's.
  sessionId = "different";
  ({ handlers, select } = open());
  await handlers.session_start({ reason: "resume" }, ctx);
  await select({ provider: "p", id: "new" });
  assert.equal(saves.length, 2);
  await handlers.session_shutdown();
});
