import assert from "node:assert/strict";
import test from "node:test";

import { collectElements } from "../js/elements.js";
import { renderDoctorRows, renderReviewView, thumbFigure } from "../js/render.js";
import {
  buildEditPayload,
  collectOptionalPaths,
  createReviewState,
  deleteBoundarySelection,
  hasPendingEdits,
  parseTimestamp,
  promoteRejectedSelection,
  removeManualCut,
  setBoundaryEdit,
  setClipTrim,
  stageManualCut,
  toggleBoundarySelection,
} from "../js/review_model.js";
import { bindPathPickers, createStageRunners, focusSettingField } from "../js/stages.js";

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
    alt: "",
    src: "",
    textContent: "",
    className: "",
    open: false,
    disabled: false,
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

test("parseTimestamp parses seconds and HH:MM:SS.mmm and rejects invalid input", () => {
  assert.equal(parseTimestamp("12.5"), 12.5);
  assert.equal(parseTimestamp("01:02:03.500"), 3723.5);
  assert.equal(parseTimestamp("02:03"), 123);
  assert.equal(parseTimestamp(""), null);
  assert.equal(parseTimestamp("-1"), null);
  assert.equal(parseTimestamp("01:02:03:04"), null);
  assert.equal(parseTimestamp("01:99:00"), null);
  assert.equal(parseTimestamp("01:xx"), null);
  assert.equal(parseTimestamp("abc"), null);
  assert.equal(parseTimestamp(/** @type {any} */ (null)), null);
});

test("review_model covers all toggle, cut, edit, trim, and path collection branches", () => {
  const state = createReviewState({
    run_dir: "/work/tape/run-01",
    slug: "tape",
    boundaries: [{ index: 0, start: 10, end: 11, kind: "gap", confidence: "high", reason: "g" }],
    rejected: [{ index: 0, t: 20, reason: "low" }],
    dropped: [{ index: 0, start: 2, end: 2.5, start_clock: "00:00:02.000", end_clock: "00:00:02.500", reason: "short" }],
    clips: [{ index: 1, start: 0, end: 10, trim_head: 0, trim_tail: 0, flags: [] }],
  });
  assert.equal(hasPendingEdits(state), false);
  toggleBoundarySelection(state, 0);
  toggleBoundarySelection(state, 0);
  deleteBoundarySelection(state, 0);
  deleteBoundarySelection(state, 0);
  promoteRejectedSelection(state, 0);
  promoteRejectedSelection(state, 0);
  stageManualCut(state, 15.25);
  stageManualCut(state, 15.25);
  removeManualCut(state, 15.25);
  stageManualCut(state, 15.25);
  setBoundaryEdit(state, 0, 9.5, 11.5);
  setClipTrim(state, 1, 0.25, 0.5);
  assert.equal(hasPendingEdits(state), true);
  const payload = buildEditPayload(state);
  assert.deepEqual(payload.add_cuts, [15.25]);
  assert.deepEqual(payload.boundary_edits, [{ index: 0, start: 9.5, end: 11.5 }]);
  assert.deepEqual(payload.clip_trims, [{ index: 1, trim_head: 0.25, trim_tail: 0.5 }]);
  const opts = collectOptionalPaths(
    {
      optWork: { value: "/w" },
      optWhisper: { value: " /m.bin " },
      optVad: { value: "" },
      optOllama: { value: "/o" },
      optCaption: { value: "qwen" },
    },
    true,
  );
  assert.deepEqual(opts, {
    work: "/w",
    whisper_model: "/m.bin",
    ollama_models: "/o",
    caption_model: "qwen",
  });
  assert.deepEqual(collectOptionalPaths({ optWork: { value: "/w" } }, false), {});
  toggleBoundarySelection(state, 0);
  assert.equal(state.boundaryEdits.has(0), false);
  deleteBoundarySelection(state, 0);
  assert.equal(hasPendingEdits(null), false);
});

test("render.js renders thumbnails, trims, manual cuts, boundary edits, dropped spans, and doctor actions", async () => {
  globalThis.document = /** @type {any} */ ({
    createElement: (tag) => makeEl(String(tag)),
    getElementById: (id) => makeEl(id),
  });
  const figOk = thumbFigure("data:image/jpeg;base64,AA", "before");
  assert.equal(figOk.children[0].tag, "img");
  const figBad = thumbFigure(null, "after");
  assert.equal(figBad.children[0].tag, "p");

  const state = createReviewState({
    run_dir: "/work/run-01",
    slug: "tape",
    tape: { name: "tape.mp4", duration_clock: "00:00:30" },
    clips: [
      { index: 1, start_clock: "0", end_clock: "10", duration_clock: "10", trim_head: 0, trim_tail: 0, flags: ["short"], first_stamp: "1999" },
      { index: 2, start_clock: "10", end_clock: "30", duration_clock: "20", flags: [] },
    ],
    boundaries: [
      { index: 0, start_clock: "00:00:10", end_clock: "00:00:10", kind: "cut", confidence: "high", reason: "r1" },
      { index: 1, start_clock: "00:00:20", end_clock: "00:00:21", kind: "gap", confidence: "high", reason: "r2" },
    ],
    rejected: [{ index: 0, clock: "00:00:15", reason: "low" }],
    dropped: [{ index: 0, start_clock: "00:00:02", end_clock: "00:00:03", reason: "short", thumb_start: "data:image/jpeg;base64,BB", thumb_end: null }],
  });
  stageManualCut(state, 12.5);
  state.deleted.add(0);
  state.toggled.add(1);
  state.promoted.add(0);
  let changes = 0;
  const els = collectElements();
  renderReviewView(els, state, false, () => {
    changes += 1;
  });
  // Exercise remove manual cut, invalid & valid trim edits, invalid & valid boundary edit, toggle, delete, promote.
  await els.manualCutsList.children[0].children[0].trigger("click");
  const trimHead = els.clipsBody.children[0].children[4].children[0];
  trimHead.value = "-1";
  await trimHead.trigger("change");
  trimHead.value = "0.5";
  await trimHead.trigger("change");
  const trimTail = els.clipsBody.children[0].children[5].children[0];
  trimTail.value = "0.2";
  await trimTail.trigger("change");
  const b0 = els.boundariesList.children[0];
  b0.children[3].children[0].value = "9.5";
  b0.children[3].children[1].value = "10.5";
  await b0.children[3].children[0].trigger("change");
  // Re-render to exercise staged boundaryEdits/clipTrims display branches, plus invalid time edit.
  b0.children[3].children[0].value = "20";
  b0.children[3].children[1].value = "10";
  await b0.children[3].children[1].trigger("change");
  renderReviewView(els, state, false, () => {
    changes += 1;
  });
  await b0.children[5].children[0].trigger("click");
  await b0.children[5].children[1].trigger("click");
  await els.rejectedList.children[0].children[3].children[0].trigger("click");
  assert.ok(changes >= 6);
  assert.equal(els.droppedList.children.length, 1);
  // Render without optional dropped section / manual cuts list / dropped array.
  renderReviewView(
    { ...els, droppedSection: null, droppedList: null, manualCutsList: null },
    createReviewState({
      run_dir: "/r",
      tape: { name: "t.mp4", duration_clock: "1" },
      clips: [],
      boundaries: [],
      rejected: [],
    }),
    true,
    () => {},
  );

  // Also test missing element throw in collectElements.
  globalThis.document = /** @type {any} */ ({ getElementById: () => null });
  assert.throws(() => collectElements(), /Missing required element/);

  // Doctor rows: setup-models + open-settings actions.
  const list = makeEl("ul");
  let setupCalls = 0;
  /** @type {string[]} */
  const opened = [];
  globalThis.document = /** @type {any} */ ({ createElement: (tag) => makeEl(String(tag)) });
  renderDoctorRows(
    /** @type {any} */ (list),
    [
      { label: "Whisper", status: "warn", detail: "missing", fix_action: "setup-models" },
      { label: "Work", status: "fail", detail: "bad", fix_action: "open-settings:work" },
      { label: "ffmpeg", status: "ok", detail: "/bin/ffmpeg", fix_action: null },
    ],
    () => {
      setupCalls += 1;
    },
    (k) => opened.push(k),
  );
  await list.children[0].children[1].trigger("click");
  await list.children[1].children[1].trigger("click");
  assert.equal(setupCalls, 1);
  assert.deepEqual(opened, ["work"]);
});

test("stages.js covers focusSettingField, bindPathPickers, and all stage runners", async () => {
  const els = {
    pathsSection: makeEl("details"),
    optWork: makeEl("input"),
    optWhisper: makeEl("input"),
    optVad: makeEl("input"),
    optOllama: makeEl("input"),
    optCaption: makeEl("input"),
    optKeepDest: makeEl("input"),
    pickWorkBtn: makeEl("button"),
    pickWhisperBtn: null,
    cleanModeSelect: Object.assign(makeEl("select"), { value: "video+audio" }),
    tapeInput: Object.assign(makeEl("input"), { value: "/t.mp4" }),
  };
  focusSettingField(els, "work");
  assert.equal(els.pathsSection.open, true);
  assert.equal(els.optWork.focused, true);

  /** @type {string[]} */
  const banners = [];
  let failPicker = false;
  const fakeBridge = {
    /** @param {string} action */
    call: async (action) => {
      if (failPicker) throw new Error("picker boom");
      if (action === "choose-folder") return { path: "/picked/work" };
      if (action === "replan-run") return { exit: 0, report: "ok", result: { run_dir: "/work/run-02" } };
      if (action === "clean-clips") return { exit: 1, report: "" };
      return { exit: 0, report: `${action} done\n`, result: {} };
    },
    receive: () => true,
    pendingCount: () => 0,
  };
  bindPathPickers(els, fakeBridge, (txt) => banners.push(txt));
  await els.pickWorkBtn.trigger("click");
  assert.equal(els.optWork.value, "/picked/work");
  failPicker = true;
  await els.pickWorkBtn.trigger("click");
  assert.match(banners.at(-1) || "", /picker boom/);
  failPicker = false;

  /** @type {string[]} */
  const loaded = [];
  let state = /** @type {any} */ (null);
  const runners = createStageRunners({
    els,
    bridge: fakeBridge,
    getState: () => state,
    isBusy: () => false,
    setBusy: () => {},
    showBanner: (txt) => banners.push(txt),
    loadRun: async (dir) => {
      loaded.push(dir);
    },
    isLoopback: false,
  });
  // No state loaded yet -> no-op.
  assert.equal(await runners.runClean(), null);
  state = { runDir: "/work/run-01" };
  await runners.runClean();
  await runners.runCategorize();
  await runners.runReplan();
  assert.deepEqual(loaded, ["/work/run-02"]);
  await runners.runCompare(true);
  await runners.runKeep();
  assert.match(banners.at(-1) || "", /Keep destination/);
  els.optKeepDest.value = "/kept";
  await runners.runKeep();
  els.cleanModeSelect.value = "video";
  els.tapeInput.value = "";
  await runners.runClean();
  await runners.runCategorize();
  await runners.runCompare(false);
  failPicker = true;
  await runners.runCompare(false);
  assert.match(banners.at(-1) || "", /picker boom/);
  // Test focusSettingField without pathsSection or matching input, and picker returning empty path.
  focusSettingField({}, "missing");
  const emptyPickerBridge = {
    call: async () => ({ path: "" }),
    receive: () => true,
    pendingCount: () => 0,
  };
  const emptyBtn = makeEl("button");
  const emptyInput = makeEl("input");
  bindPathPickers({ pickWorkBtn: emptyBtn, optWork: emptyInput }, emptyPickerBridge, () => {});
  await emptyBtn.trigger("click");
  assert.equal(emptyInput.value, "");
});
