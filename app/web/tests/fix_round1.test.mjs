import assert from "node:assert/strict";
import test from "node:test";

import { renderDoctorRows, renderReviewView } from "../js/render.js";
import {
  createReviewState,
  parseCrf,
  parseTimestamp,
  setBoundaryEdit,
} from "../js/review_model.js";
import {
  applyLoopbackControls,
  createStageRunners,
  focusSettingField,
} from "../js/stages.js";

/** @param {string} tag */
function makeEl(tag) {
  /** @type {Set<string>} */
  const classes = new Set();
  /** @type {Map<string, Array<() => any>>} */
  const listeners = new Map();
  /** @type {any[]} */
  const children = [];
  return {
    tag,
    value: "",
    type: "",
    step: "",
    min: "",
    textContent: "",
    className: "",
    open: false,
    disabled: false,
    readOnly: false,
    focused: false,
    children,
    classList: {
      add: (/** @type {string[]} */ ...names) => names.forEach((n) => classes.add(n)),
      remove: (/** @type {string[]} */ ...names) => names.forEach((n) => classes.delete(n)),
      contains: (/** @type {string} */ n) => classes.has(n),
      toggle: (/** @type {string} */ n, /** @type {boolean} */ force) => {
        if (force) classes.add(n);
        else classes.delete(n);
      },
    },
    setAttribute: () => {},
    focus() {
      this.focused = true;
    },
    replaceChildren() {
      children.length = 0;
    },
    append(...nodes) {
      children.push(...nodes);
    },
    appendChild(node) {
      children.push(node);
      return node;
    },
    addEventListener(evt, fn) {
      const list = listeners.get(evt) || [];
      list.push(fn);
      listeners.set(evt, list);
    },
    async trigger(evt) {
      for (const fn of listeners.get(evt) || []) {
        await fn();
      }
    },
  };
}

test("F03/F04/F14: loopback replan skips loadRun, keep hidden when unset, prototype keys ignored, nullable cleanModeSelect", async () => {
  const els = {
    openRunBtn: makeEl("button"),
    cancelBtn: makeEl("button"),
    revealBtn: makeEl("button"),
    pathsSection: makeEl("details"),
    tapeInput: Object.assign(makeEl("input"), { value: "/t.mp4" }),
    closeReviewBtn: Object.assign(makeEl("button"), {}),
    keepOutputsBtn: makeEl("button"),
    optKeepDest: makeEl("input"),
    optWork: makeEl("input"),
    optWhisper: makeEl("input"),
    cleanModeSelect: null,
  };
  els.closeReviewBtn.classList.add("hidden");
  applyLoopbackControls(els, null);
  assert.equal(els.keepOutputsBtn.classList.contains("hidden"), true);

  els.keepOutputsBtn.classList.remove("hidden");
  applyLoopbackControls(els, "/kept/dir");
  assert.equal(els.optKeepDest.value, "/kept/dir");
  assert.equal(els.keepOutputsBtn.classList.contains("hidden"), false);

  // F14: prototype property names must not match focusSettingField.
  focusSettingField(els, "toString");
  focusSettingField(els, "constructor");
  assert.equal(els.optWork.focused, false);

  /** @type {string[]} */
  const loaded = [];
  /** @type {Array<{action: string, req: Record<string, any>}>} */
  const calls = [];
  /** @type {string[]} */
  const banners = [];
  const bridge = {
    /** @param {string} action @param {Record<string, any>} req */
    call: async (action, req) => {
      calls.push({ action, req });
      if (action === "replan-run") {
        return { exit: 0, report: "Replanned into run-02\n", result: { run_dir: "/work/run-02" } };
      }
      return { exit: 0, report: "", result: {} };
    },
    receive: () => true,
    pendingCount: () => 0,
  };
  els.optWork.value = "/work";
  els.optWhisper.value = "/w.bin";
  const runners = createStageRunners({
    els,
    bridge,
    getState: () => ({ runDir: "/work/run-01" }),
    isBusy: () => false,
    setBusy: () => {},
    showBanner: (txt) => banners.push(txt),
    loadRun: async (dir) => {
      loaded.push(dir);
    },
    isLoopback: true,
  });

  // F03: loopback replan keeps success banner and does NOT auto-call loadRun (would 403).
  await runners.runReplan();
  assert.deepEqual(loaded, []);
  assert.match(banners.at(-1) || "", /Replanned into run-02/);
  assert.match(banners.at(-1) || "", /Re-open Review/);

  // F14: nullable cleanModeSelect defaults to "video".
  await runners.runClean();
  assert.equal(calls.at(-1)?.req.clean_mode, "video");
});

test("F05 parity: stages.js sends model keys only for categorize-clips and work only when not loopback", async () => {
  const els = {
    optWork: Object.assign(makeEl("input"), { value: "/w" }),
    optWhisper: Object.assign(makeEl("input"), { value: "/w.bin" }),
    optKeepDest: Object.assign(makeEl("input"), { value: "/k" }),
    cleanModeSelect: Object.assign(makeEl("select"), { value: "video" }),
    tapeInput: Object.assign(makeEl("input"), { value: "/t.mp4" }),
  };
  /** @type {Array<{action: string, req: Record<string, any>}>} */
  const calls = [];
  const runners = createStageRunners({
    els,
    bridge: {
      call: async (action, req) => {
        calls.push({ action, req });
        return { exit: 0, report: "ok", result: {} };
      },
      receive: () => true,
      pendingCount: () => 0,
    },
    getState: () => ({ runDir: "/w/run-01" }),
    isBusy: () => false,
    setBusy: () => {},
    showBanner: () => {},
    loadRun: async () => {},
    isLoopback: false,
  });
  await runners.runClean();
  assert.equal("whisper_model" in calls[0].req, false);
  assert.equal(calls[0].req.work, "/w");
  await runners.runKeep();
  assert.equal("whisper_model" in calls[1].req, false);
  await runners.runCategorize();
  assert.equal(calls[2].req.whisper_model, "/w.bin");
  assert.equal(calls[2].req.work, "/w");
});

test("F12 & branch coverage: render.js shows inline error and reverts invalid boundary times", async () => {
  globalThis.document = /** @type {any} */ ({
    createElement: (tag) => makeEl(String(tag)),
    getElementById: (id) => makeEl(id),
  });
  const state = createReviewState({
    run_dir: "/w/run-01",
    slug: "tape",
    tape: { name: "tape.mp4", duration_clock: "00:00:30" },
    clips: [],
    boundaries: [
      { index: 0, start_clock: "00:00:10", end_clock: "00:00:12", kind: "cut", confidence: "high", reason: "r" },
    ],
    rejected: [],
    dropped: [],
  });
  const els = {
    summary: makeEl("p"),
    cutBar: makeEl("div"),
    clipsSection: makeEl("div"),
    boundariesSection: makeEl("div"),
    rejectedSection: makeEl("div"),
    droppedSection: makeEl("div"),
    applyEditsBtn: makeEl("button"),
    clipsBody: makeEl("tbody"),
    manualCutsList: makeEl("div"),
    boundariesList: makeEl("div"),
    rejectedList: makeEl("div"),
    droppedList: makeEl("div"),
  };
  let changes = 0;
  renderReviewView(els, state, false, () => {
    changes += 1;
  });
  const card = els.boundariesList.children[0];
  const editRow = card.children[3];
  const errNote = card.children[4];
  editRow.children[0].value = "bad";
  editRow.children[1].value = "12";
  await editRow.children[0].trigger("change");
  assert.equal(editRow.children[0].value, "00:00:10");
  assert.equal(errNote.classList.contains("hidden"), false);
  assert.match(errNote.textContent, /valid start <= end/i);
  assert.equal(changes, 0);

  // Now stage a valid edit, then enter an invalid edit -> reverts to staged numeric values.
  editRow.children[0].value = "9";
  editRow.children[1].value = "11";
  await editRow.children[0].trigger("change");
  assert.equal(changes, 1);
  assert.equal(errNote.classList.contains("hidden"), true);
  setBoundaryEdit(state, 0, 9, 11);
  editRow.children[0].value = "20";
  editRow.children[1].value = "10";
  await editRow.children[1].trigger("change");
  assert.equal(editRow.children[0].value, "9");
  assert.equal(editRow.children[1].value, "11");
  assert.equal(errNote.classList.contains("hidden"), false);

  // Cover parseTimestamp overflow, parseCrf null, and renderDoctorRows without onOpenSetting.
  assert.equal(parseTimestamp("1e999"), null);
  assert.equal(parseCrf(/** @type {any} */ (null)), null);
  const ul = makeEl("ul");
  renderDoctorRows(
    /** @type {any} */ (ul),
    [{ label: "Work", status: "fail", detail: "bad", fix_action: "open-settings:work" }],
    () => {},
  );
  assert.equal(ul.children[0].children.length, 1);

  // Cover render.js clipTrims nullish defaults and non-array data.dropped with droppedList present.
  const stateNoTrim = createReviewState({
    run_dir: "/w/run-02",
    slug: "tape",
    tape: { name: "tape.mp4", duration_clock: "00:00:10" },
    clips: [{ index: 1, start_clock: "0", end_clock: "10", duration_clock: "10", flags: [] }],
    boundaries: [],
    rejected: [],
  });
  renderReviewView(els, stateNoTrim, false, () => {});
  const trimCellInput = els.clipsBody.children[0].children[4].children[0];
  trimCellInput.value = "0.3";
  await trimCellInput.trigger("change");
  assert.equal(stateNoTrim.clipTrims.get(1)?.trim_head, 0.3);
  assert.equal(stateNoTrim.clipTrims.get(1)?.trim_tail, 0);
  assert.equal(els.droppedList.children.length, 0);

  // Cover stages.js empty loopback replan report, failed replan, null optKeepDest, and busy guard.
  /** @type {string[]} */
  const extraBanners = [];
  const edgeRunners = createStageRunners({
    els: { tapeInput: makeEl("input"), optKeepDest: null },
    bridge: {
      call: async (action) =>
        action === "replan-run"
          ? { exit: 0, report: "", result: { run_dir: "/w/run-02" } }
          : { exit: 0, report: "", result: {} },
      receive: () => true,
      pendingCount: () => 0,
    },
    getState: () => ({ runDir: "/w/run-01" }),
    isBusy: () => false,
    setBusy: () => {},
    showBanner: (txt) => extraBanners.push(txt),
    loadRun: async () => {},
    isLoopback: true,
  });
  await edgeRunners.runReplan();
  assert.match(extraBanners.at(-1) || "", /replan-run finished\. Re-open Review/);
  assert.equal(await edgeRunners.runKeep(), null);
  assert.match(extraBanners.at(-1) || "", /Keep destination/);
  const busyRunners = createStageRunners({
    els: { tapeInput: makeEl("input"), optKeepDest: makeEl("input") },
    bridge: {
      call: async () => ({ exit: 0, report: "", result: {} }),
      receive: () => true,
      pendingCount: () => 0,
    },
    getState: () => ({ runDir: "/w/run-01" }),
    isBusy: () => true,
    setBusy: () => {},
    showBanner: () => {},
    loadRun: async () => {},
    isLoopback: false,
  });
  assert.equal(await busyRunners.runClean(), null);
  // Exercise the finally unwind branch when showBanner throws inside catch.
  let busyReset = false;
  const throwingRunners = createStageRunners({
    els: { tapeInput: makeEl("input"), optKeepDest: makeEl("input") },
    bridge: {
      call: async () => {
        throw new Error("boom");
      },
      receive: () => true,
      pendingCount: () => 0,
    },
    getState: () => ({ runDir: "/w/run-01" }),
    isBusy: () => false,
    setBusy: (b) => {
      if (!b) busyReset = true;
    },
    showBanner: () => {
      throw new Error("banner fail");
    },
    loadRun: async () => {},
    isLoopback: false,
  });
  await assert.rejects(() => throwingRunners.runClean(), /banner fail/);
  assert.equal(busyReset, true);
});
