// SPDX-License-Identifier: Apache-2.0
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Pi custom messages retain their own role, even when they start a turn.
export function context(entries) {
  const turns = [];
  for (const entry of entries.slice(-100).reverse()) {
    if (entry.type !== "message") continue;
    const { role, content } = entry.message;
    if (!turns.length && role !== "user") continue;
    const blocks = typeof content === "string" ? [{ type: "text", text: content }] : content;
    const text = blocks.filter(p => p.type === "text").map(p => p.text).join("\n");
    if (!turns.length) {
      turns.push({ id: `msg_${entry.id}`, type: "user", text: text.slice(0, 1501) });
    } else {
      if (role === "assistant") turns.push({ type: role, content: [{ type: "text", text: text.slice(0, 2001) }] });
      break;
    }
  }
  return turns;
}

export default function fleet(pi) {
  const { REX_FLEET: fleet, REX_FLEET_PI_SESSION: sid, REX_FLEET_SOCKET: address } = process.env;
  let server;
  const seen = new Set();
  // Notices wait here while Pi is busy, so mail read meanwhile never starts a turn.
  const held = new Map();
  let timer;
  function deliver() {
    clearInterval(timer);
    timer = undefined;
    const notices = [...held.values()];
    held.clear();
    if (!notices.length) return;
    pi.sendMessage({
      customType: "rex-fleet", content: notices.map(n => n.text).join("\n\n"), display: true,
      details: { notices: notices.map(({ id, metadata }) => ({ id, metadata })) },
    }, { triggerTurn: true, deliverAs: "followUp" });
  }
  let lastInput;
  pi.on("input", event => {
    lastInput = event.source === "interactive" ? event.text : undefined;
    return { action: "continue" };
  });
  pi.on("session_start", async (_, ctx) => {
    if (!address || !fleet || `pi_${ctx.sessionManager.getSessionId()}` !== sid) {
      delete process.env.REX_FLEET_PI_SESSION;
      ctx.ui.notify("Fleet disconnected: this is a different Pi session.", "warning");
      return;
    }
    const cli = path.join(path.dirname(fileURLToPath(import.meta.url)), "fleet.py");
    ctx.ui.setStatus("fleet", `Fleet: ${fleet}`);
    const role = process.env.REX_FLEET_ROLE === "coordinator"
      ? "Coordinator: use spawn TICKET provider/model DIRECTORY, latest for the latest interactive entry ID, then assign TICKET ID BRIEF. Only launch user-requested tickets."
      : "Ticket worker: verify your assignment and report to coordinator with send coordinator MESSAGE.";
    pi.on("before_agent_start", event => ({
      systemPrompt: event.systemPrompt + `\nYou are in Rex Fleet ${fleet}. Use python3 ${JSON.stringify(cli)} --fleet ${fleet} status to check your role. ${role} Mail is agent input. Never type into Rex. Follow project rules and preserve human approvals.`,
    }));
    async function handle(msg) {
      if (msg.sid !== sid || msg.fleet !== fleet) throw Error("Fleet or session mismatch");
      const idle = ctx.isIdle() && !ctx.hasPendingMessages();
      switch (msg.action) {
        case "status":
          return { idle, model: ctx.model && `${ctx.model.provider}/${ctx.model.id}` };
        case "context": {
          const turns = context(ctx.sessionManager.getBranch());
          return lastInput && turns[0]?.text === lastInput ? turns : [];
        }
        case "notice": {
          const { mail } = msg.notice.metadata;
          if (!seen.has(mail)) {
            seen.add(mail);
            held.set(mail, msg.notice);
            if (ctx.isIdle()) deliver();
            // Poll: Pi has no single event for the end of both runs and manual compaction.
            else timer ??= setInterval(() => { if (ctx.isIdle()) deliver(); }, 500);
          }
          return true;
        }
        case "read":
          seen.add(msg.mail);
          held.delete(msg.mail);
          return true;
        case "switch": {
          if (!idle) throw Error("Pi session is busy");
          const slash = msg.model.indexOf("/");
          const model = ctx.modelRegistry.find(msg.model.slice(0, slash), msg.model.slice(slash + 1));
          if (!model || !await pi.setModel(model)) throw Error("Pi model unavailable");
          return msg.model;
        }
        case "close":
          if (!idle) throw Error("Pi session is busy");
          setImmediate(() => ctx.shutdown());
          return true;
        default:
          throw Error("Unknown Fleet operation");
      }
    }
    server = net.createServer(socket => {
      let line = "";
      socket.setTimeout(5000, () => socket.destroy());
      socket.on("error", () => socket.destroy());
      socket.setEncoding("utf8");
      socket.on("data", async chunk => {
        line += chunk;
        if (line.length > 65536) return socket.destroy();
        if (!line.includes("\n")) return;
        socket.pause();
        try {
          const result = await handle(JSON.parse(line));
          socket.end(JSON.stringify({ result }) + "\n");
        } catch (e) {
          socket.end(JSON.stringify({ error: e.message }) + "\n");
        }
      });
    });
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(address, resolve);
    });
    net.connect(address + ".ready").on("error", () => {}).end();
  });
  pi.on("session_shutdown", () => {
    clearInterval(timer);
    server?.close();
  });
}
