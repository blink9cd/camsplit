import assert from "node:assert/strict";
import test from "node:test";

import { BridgeError, createBridge } from "../js/bridge.js";

test("createBridge posts {id, action, request} and resolves JSON string replies", async () => {
  const posted = [];
  const events = [];
  const bridge = createBridge(
    (msg) => posted.push(msg),
    (ev) => events.push(ev),
  );

  const pending = bridge.call("load-run", { run_dir: "/tmp/run-01" });
  assert.equal(posted.length, 1);
  assert.equal(posted[0].action, "load-run");
  assert.deepEqual(posted[0].request, { run_dir: "/tmp/run-01" });
  assert.equal(bridge.pendingCount(), 1);

  const ok = bridge.receive(
    JSON.stringify({
      id: posted[0].id,
      ok: true,
      reply: { schema: 1, exit: 0, result: { slug: "holiday" } },
    }),
  );
  assert.equal(ok, true);
  assert.equal(bridge.pendingCount(), 0);
  const reply = await pending;
  assert.equal(reply.result.slug, "holiday");
  assert.equal(events.length, 0);
});

test("createBridge rejects with BridgeError on ok:false and unknown kinds", async () => {
  const posted = [];
  const bridge = createBridge((msg) => posted.push(msg), () => {});

  const p1 = bridge.call("cut-plan", {});
  bridge.receive(
    JSON.stringify({
      id: posted[0].id,
      ok: false,
      error: { kind: "canceled", detail: "stopped by user" },
    }),
  );
  await assert.rejects(p1, (err) => err instanceof BridgeError && err.kind === "canceled");

  const p2 = bridge.call("doctor", {});
  bridge.receive({
    id: posted[1].id,
    ok: false,
    error: { kind: "weird", detail: "oops" },
  });
  await assert.rejects(
    p2,
    (err) => err instanceof BridgeError && err.kind === "bad-message",
  );
});

test("createBridge routes menu, open-recent, and recent-missing events and drops invalid JSON", () => {
  const events = [];
  const bridge = createBridge(() => {}, (ev) => events.push(ev));

  assert.equal(bridge.receive("not-json"), false);
  assert.equal(bridge.receive(JSON.stringify({ id: "unknown", ok: true, reply: {} })), false);
  assert.equal(
    bridge.receive(JSON.stringify({ event: "menu", item: "doctor", target: "doctor" })),
    true,
  );
  assert.equal(
    bridge.receive(JSON.stringify({ event: "menu", item: "open-recent", path: "/tmp/r" })),
    true,
  );
  assert.deepEqual(events, [
    { event: "menu", item: "doctor", target: "doctor" },
    { event: "menu", item: "open-recent", path: "/tmp/r" },
  ]);
});
