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
  });
  const handlers = {};
  const sent = [];
  let idle = false;
  const ctx = {
    ui: { setStatus() {} },
    isIdle: () => idle, hasPendingMessages: () => false,
    sessionManager: {
      getSessionId: () => "example",
    },
  };
  fleet({ on: (event, fn) => { handlers[event] = fn; }, sendMessage: (...args) => sent.push(args) });
  t.after(() => {
    handlers.session_shutdown();
    fs.rmSync(dir, { recursive: true, force: true });
  });
  await handlers.session_start({}, ctx);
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
  t.mock.timers.enable({ apis: ["setInterval"] });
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
});
