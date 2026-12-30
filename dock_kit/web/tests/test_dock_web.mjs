import test from "node:test";
import assert from "node:assert/strict";

import {
  BridgeError,
  createBridge,
  createDockBridge,
} from "../js/bridge.js";
import {
  computePollIntervalMs,
  evaluateOfferWhen,
  extractCallouts,
  extractTracksView,
  filterOfferedActions,
  findJobById,
  formatProgress,
  formatTemplate,
  groupSettingsSpecs,
  itemDirectory,
  itemDisplayName,
  jobStatusKind,
  readDottedValue,
  selectInitialOrFocusedJob,
  validateSettingValue,
} from "../js/state.js";

test("state: computePollIntervalMs, selectInitialOrFocusedJob, findJobById, jobStatusKind", () => {
  assert.equal(computePollIntervalMs(null), 5000);
  assert.equal(computePollIntervalMs({ running: null, waiting: [] }), 5000);
  assert.equal(computePollIntervalMs({ running: { job_id: "j1" } }), 1000);
  assert.equal(computePollIntervalMs({ waiting: [{ job_id: "j2" }] }), 1000);
  assert.equal(computePollIntervalMs({ pending: [{ job_id: "j3" }] }), 1000);
  assert.equal(computePollIntervalMs({ draining: true }), 1000);

  assert.equal(selectInitialOrFocusedJob(null, "a", "b"), null);
  const st = {
    running: { job_id: "r1" },
    waiting: [{ job_id: "w1" }, {}],
    history: [{ job_id: "h1" }, { job_id: "h2" }],
  };
  assert.equal(selectInitialOrFocusedJob(st, "h1", "h2"), "h2");
  assert.equal(selectInitialOrFocusedJob(st, "h1", "nope"), "h1");
  assert.equal(selectInitialOrFocusedJob(st, "nope", null), "r1");
  assert.equal(
    selectInitialOrFocusedJob({ pending: [{ job_id: "p1" }] }, null, null),
    "p1",
  );
  assert.equal(
    selectInitialOrFocusedJob({ history: [{ job_id: "h1" }] }, null, null),
    "h1",
  );
  assert.equal(selectInitialOrFocusedJob({}, null, null), null);

  assert.equal(findJobById(null, "r1"), null);
  assert.equal(findJobById(st, null), null);
  assert.equal(findJobById(st, "r1")?.job_id, "r1");
  assert.equal(findJobById(st, "w1")?.job_id, "w1");
  assert.equal(findJobById(st, "h2")?.job_id, "h2");
  assert.equal(findJobById({ history: [] }, "missing"), null);
  assert.equal(findJobById({}, "missing"), null);

  assert.equal(jobStatusKind({ job_id: "r1" }, "r1", new Set()), "running");
  assert.equal(jobStatusKind({ job_id: "w1" }, null, new Set(["w1"])), "pending");
  assert.equal(jobStatusKind({ status: "REFUSED" }), "refused");
  assert.equal(jobStatusKind({ status: "unknown", exit_code: 0 }), "ok");
  assert.equal(jobStatusKind({ exit_code: -4 }), "stopped");
  assert.equal(jobStatusKind({ exit_code: 130 }), "stopped");
  assert.equal(jobStatusKind({ exit_code: 143 }), "stopped");
  assert.equal(jobStatusKind({ exit_code: -15 }), "stopped");
  assert.equal(jobStatusKind({ exit_code: -3 }), "refused");
  assert.equal(jobStatusKind({ exit_code: -2 }), "failed");
  assert.equal(jobStatusKind({ exit_code: -1 }), "failed");
  assert.equal(jobStatusKind({ exit_code: 2 }), "failed");
});

test("state: filterOfferedActions, evaluateOfferWhen, groupSettingsSpecs", () => {
  assert.deepEqual(evaluateOfferWhen(null, {}, null), { offered: true, reason: null });
  const ow = {
    field: "shrink",
    above: 0,
    reason: "Within limit",
    because: [
      { field: "coverless", above: 0, reason: "No cover" },
      { field: "empty", reason: null },
    ],
  };
  assert.deepEqual(
    evaluateOfferWhen(ow, { values: { shrink: "0", coverless: "1" } }, null),
    { offered: false, reason: "No cover" },
  );
  assert.deepEqual(
    evaluateOfferWhen({ field: "x", because: [{ field: "y" }] }, { values: { x: "0", y: "2" } }, null),
    { offered: false, reason: null },
  );
  assert.deepEqual(
    evaluateOfferWhen({ field: "x" }, { values: { x: "NaN" } }, { x: "3" }),
    { offered: false, reason: null },
  );
  assert.deepEqual(
    evaluateOfferWhen({ field: "nested.n" }, { values: {} }, { nested: { n: 2 } }),
    { offered: true, reason: null },
  );
  assert.deepEqual(
    evaluateOfferWhen({ field: "x", reason: "No" }, { values: {} }, null),
    { offered: false, reason: "No" },
  );

  const actions = [
    null,
    { name: "run", label: "Fix", offered_on: ["run"] },
    { name: "all", label: "All", offered_on: "*" },
    { name: "star", label: "Star", offered_on: ["*"] },
    { name: "global", label: "Global", scope: "global", offered_on: ["*"] },
    { name: "other", label: "Other", offered_on: ["sync"] },
  ];
  assert.deepEqual(filterOfferedActions(null, {}, null), []);
  assert.deepEqual(filterOfferedActions(actions, { item: "" }, null), []);
  assert.deepEqual(
    filterOfferedActions(actions, { item: "C:\\a" }, null).map((a) => a.name),
    ["run", "all", "star"],
  );

  assert.deepEqual(groupSettingsSpecs(null, null), []);
  const grouped = groupSettingsSpecs(
    [
      { key: "a", group: "G1" },
      { key: "b" },
      { key: "c", group: "G1" },
    ],
    ["G1"],
  );
  assert.equal(grouped.length, 2);
  assert.equal(grouped[0].collapsed, true);
  assert.equal(grouped[0].items.length, 2);
  assert.equal(grouped[1].group, "General");
  assert.equal(grouped[1].collapsed, false);
});

test("state: paths, templates, dotted values, progress, callouts, tracks, validation", () => {
  assert.equal(itemDisplayName(""), "Global");
  assert.equal(itemDisplayName("C:\\Music\\Album\\"), "Album");
  assert.equal(itemDisplayName("/"), "/");
  assert.equal(itemDirectory(""), "");
  assert.equal(itemDirectory("C:\\Music\\Album\\01.mp3"), "C:\\Music\\Album");
  assert.equal(itemDirectory("C:\\Music\\Album"), "C:\\Music\\Album");
  assert.equal(itemDirectory("01.mp3"), "01.mp3");

  assert.deepEqual(readDottedValue({ a: 1 }, ""), { a: 1 });
  assert.equal(readDottedValue(null, "a.b"), undefined);
  assert.equal(readDottedValue({ a: "x" }, "a.b"), undefined);

  assert.equal(formatTemplate("{n} {n:item|items} {missing}", { n: 1 }), "1 item ");
  assert.equal(formatTemplate("{n} {n:item|items}", { n: 2 }), "2 items");

  assert.deepEqual(formatProgress(null), { pct: null, label: "Working…" });
  assert.deepEqual(
    formatProgress({ progress: "step 1", progress_values: { done: 3, total: 4 } }),
    { pct: 75, label: "step 1" },
  );

  assert.deepEqual(extractCallouts(null, null, null), []);
  const callouts = extractCallouts(
    {
      callouts: [
        { field: "square", text: "Off by {off_square}", fallback_text: "Off square", action: "square" },
        { field: "square", text: "Missing {nope}" },
        { field: "zero", text: "Ignored" },
        { field: "ok", tone: "review", text: "Count {ok}" },
        { field: "ok", above: 2, text: "At threshold ignored" },
        { field: "ok", above: 1, text: "Above threshold {ok}" },
      ],
    },
    { values: { square: "1", zero: "0", ok: "2" } },
    { extra: 1 },
  );
  assert.equal(callouts.length, 4);
  assert.equal(callouts[0].text, "Off square");
  assert.equal(callouts[0].tone, "info");
  assert.equal(callouts[1].text, "Missing ");
  assert.equal(callouts[2].text, "Count 2");
  assert.equal(callouts[2].action, null);
  assert.equal(callouts[3].text, "Above threshold 2");
  assert.deepEqual(extractCallouts({ callouts: [{ field: "a", text: "hi" }] }, {}, null), []);

  assert.equal(extractTracksView(null, {}), null);
  assert.equal(extractTracksView({ schema: { field: "s", equals: 1 }, list: "t" }, { s: 2 }), null);
  assert.equal(extractTracksView({ list: "t" }, { t: "not-array" }), null);

  const tv = extractTracksView(
    {
      schema: { field: "schema", equals: 1 },
      list: "tracks",
      name: "path",
      outcome: "status",
      details: [["Src", "src"]],
      overrides: [{ path: "err.type", equals: "Stop", outcome: "stopped", tone: "quiet" }],
      look_if_nonempty: ["flags", "warn"],
      outcomes: { ok: "done" },
      reasons: [
        { path: "flags", text: "flag:{msg}" },
        { path: "err", text: "{detail}" },
        { path: "plain", text: "{line}" },
        { path: "arr_str", text: "{line}" },
        { path: "empty_obj", text: "{nope}" },
      ],
      notes: { ok: "all good" },
      changes: "ch",
      run_notes: "rn",
      run_errors: "re",
    },
    {
      schema: 1,
      rn: ["noteA"],
      re: ["errA"],
      tracks: [
        {
          path: "01.mp3",
          status: "ok",
          src: "db",
          flags: [{ msg: "short" }],
          err: { type: "Stop", detail: "halted" },
          plain: "extra",
          arr_str: ["s1"],
          empty_obj: {},
          ch: ["tag"],
        },
        { path: null, status: null, src: null, warn: true },
        { path: "03.mp3", status: "ok" },
      ],
    },
  );
  assert.ok(tv);
  assert.equal(tv.rows.length, 3);
  assert.equal(tv.rows[0].tone, "look");
  assert.equal(tv.rows[1].tone, "look");
  assert.deepEqual(tv.runNotes, ["noteA"]);
  assert.deepEqual(tv.runErrors, ["errA"]);

  const minimalTv = extractTracksView({ list: "tracks", name: "n", outcome: "o" }, { tracks: [{ n: "a", o: "b" }] });
  assert.ok(minimalTv);
  assert.deepEqual(minimalTv.runNotes, []);

  assert.equal(validateSettingValue({ key: "s", kind: "switch" }, false), null);
  assert.equal(validateSettingValue({ key: "r", kind: "text", required: true }, ""), "r is required.");
  assert.equal(validateSettingValue({ key: "o", label: "Opt", kind: "text" }, null), null);
  assert.ok(validateSettingValue({ key: "n", label: "Num", kind: "number" }, "abc"));
  assert.ok(validateSettingValue({ key: "n", label: "Num", kind: "number", integer: true }, "1.5"));
  assert.ok(validateSettingValue({ key: "n", label: "Num", kind: "number", min: 5 }, "2"));
  assert.ok(validateSettingValue({ key: "n", label: "Num", kind: "number", max: 5 }, "9"));
  assert.equal(validateSettingValue({ key: "n", kind: "number", integer: true, min: 1, max: 5 }, "3"), null);
  assert.ok(validateSettingValue({ key: "t", kind: "text", pattern: "^[a-z]+$" }, "123"));
  assert.equal(validateSettingValue({ key: "t", kind: "text", pattern: "^[a-z]+$" }, "abc"), null);
  assert.ok(validateSettingValue({ key: "c", kind: "choice", choices: ["a", "b"] }, "z"));
  assert.equal(validateSettingValue({ key: "c", kind: "choice", choices: ["a", "b"] }, "a"), null);
});

test("bridge: full protocol, timeouts, error kinds, and all 15 actions", async () => {
  const lowErr = createBridge(
    () => {
      throw new Error("boom");
    },
    () => {},
    { timeoutMs: 0 },
  );
  assert.throws(() => lowErr.call(""), TypeError);
  await assert.rejects(lowErr.call("ping"), (e) => e instanceof BridgeError && e.kind === "native");

  const lowTimeout = createBridge(() => {}, () => {}, { timeoutMs: 5 });
  await assert.rejects(lowTimeout.call("slow"), (e) => e instanceof BridgeError && e.kind === "timeout");
  assert.equal(lowTimeout.pendingCount(), 0);

  const low = createBridge(() => {}, () => {}, { timeoutMs: 1000 });
  assert.equal(low.receive("bad{"), false);
  assert.equal(low.receive(null), false);
  assert.equal(low.receive({}), false);
  assert.equal(low.receive({ id: "unknown" }), false);

  const p1 = low.call("a");
  low.receive(JSON.stringify({ id: "r-1", ok: false, error: null }));
  await assert.rejects(p1, (e) => e.kind === "bad-message");

  const p2 = low.call("b");
  low.receive({ id: "r-2", ok: false, error: { kind: "weird", detail: "x" } });
  await assert.rejects(p2, (e) => e.kind === "bad-message");

  const p3 = low.call("c");
  low.receive({ id: "r-3", ok: false, error: { kind: "busy" } });
  await assert.rejects(p3, (e) => e.kind === "busy");

  const noHostBridge = createDockBridge({});
  assert.equal(noHostBridge.postDroppedFiles([]), false);
  await assert.rejects(noHostBridge.getManifestUi(), (e) => e.kind === "native");

  const posted = [];
  const fakeWin = {
    webkit: { messageHandlers: { pageApp: { postMessage: (m) => posted.push(m) } } },
    pageApp: { postDroppedFiles: () => {} },
  };
  const bridge = createDockBridge(fakeWin);
  const events = [];
  const unsub = bridge.onEvent((e) => events.push(e));
  fakeWin.pageApp.receive({ event: "drop-rejected", reason: "bad" });
  assert.equal(events.length, 1);
  unsub();

  const replyOk = (reply) => {
    const last = posted[posted.length - 1];
    fakeWin.pageApp.receive({ id: last.id, ok: true, reply });
  };

  const calls = [
    [() => bridge.getManifestUi(), { schema: 1, ok: true }],
    [() => bridge.getStatus(), { schema: 1, ok: true }],
    [() => bridge.getStatus({ rows: 10, selected_job_id: "j1" }), { schema: 1, ok: true }],
    [() => bridge.enqueue(["C:\\a"], { action: "run", extra_file: "C:\\b" }), { schema: 1, ok: true }],
    [() => bridge.enqueue(["C:\\a"]), { schema: 1, ok: true }],
    [() => bridge.runGlobal("doctor"), { schema: 1, ok: true }],
    [() => bridge.stop(), { schema: 1, ok: true }],
    [() => bridge.stop("j1"), { schema: 1, ok: true }],
    [() => bridge.remove("j1"), { schema: 1, ok: true }],
    [() => bridge.forget({ all: true }), { schema: 1, ok: true }],
    [() => bridge.saveSettings({ a: 1 }), { schema: 1, ok: true }],
    [() => bridge.saveTomlSwitches({ s: true }), { schema: 1, ok: true }],
    [() => bridge.setNotifications(false), { schema: 1, ok: true }],
    [() => bridge.chooseFile({ extensions: [".mp3"], title: "Pick", multiple: true, initial_dir: "C:\\m" }), { paths: ["C:\\m\\1.mp3"] }],
    [() => bridge.chooseFile({ multiple: true }), {}],
    [() => bridge.chooseFile(), {}],
    [() => bridge.chooseFolder({ title: "Dir" }), { path: "C:\\m" }],
    [() => bridge.chooseFolder(), {}],
    [() => bridge.reveal("C:\\m"), {}],
    [() => bridge.secretStatus("tok"), { id: "tok", configured: false }],
    [() => bridge.openSecretSheet("tok"), { id: "tok", configured: true }],
    [() => bridge.openSecretSheet("tok", { clear: true }), { id: "tok", configured: false }],
  ];
  for (const [fn, rep] of calls) {
    const p = fn();
    replyOk(rep);
    await p;
  }

  const pFailDefault = bridge.stop("j1");
  replyOk({ schema: 1, ok: false });
  await assert.rejects(pFailDefault, (e) => e.kind === "backend" && e.detail === "action failed");
  assert.equal(bridge.postDroppedFiles(["x"]), true);
});
