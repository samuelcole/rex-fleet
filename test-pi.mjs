// SPDX-License-Identifier: Apache-2.0
import assert from "node:assert/strict";
import net from "node:net";
import os from "node:os";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import fleet from "./pi-fleet.mjs";

test("Pi bridge separates custom mail from interactive assignments", async t => {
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
      getBranch: () => [
        { type: "message", message: { role: "assistant", content: [{ type: "text", text: "Start APP-1?" }] } },
        { type: "message", id: "abcd", message: { role: "user", content: "yes" } },
        { type: "custom_message", content: "fake user" },
      ],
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
  assert.match((await request("context", { fleet: "other" })).error, /mismatch/);
  assert.match((await request("close")).error, /busy/);
  assert.match((await request("switch")).error, /busy/);
  const send = mail => request("notice", {
    notice: { id: `mail${mail}`, text: `Read ${mail}`, metadata: { mail } },
  });
  const tick = () => t.mock.timers.tick(500);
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
  assert.equal(sent.length, 2);
  assert.equal(sent[0][0].customType, "rex-fleet");
  assert.deepEqual(sent[0][1], { triggerTurn: true, deliverAs: "followUp" });
  handlers.input({ source: "extension", text: "yes" });
  assert.deepEqual((await request("context")).result, []);
  handlers.input({ source: "interactive", text: "yes" });
  const turns = (await request("context")).result;
  assert.equal(turns[0].id, "msg_abcd");
  assert.equal(turns[1].content[0].text, "Start APP-1?");
});
