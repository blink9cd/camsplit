import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  clipStreamUrl,
  createLibraryState,
  formatCompileSummary,
  stageYearShift,
} from "../js/library_model.js";
import { renderReviewView } from "../js/render.js";
import { createReviewState, deleteBoundarySelection, toggleBoundarySelection } from "../js/review_model.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WEB_DIR = path.resolve(HERE, "..");

const SAMPLE_LIB = {
  categorized_dir: "/work/categorized/run-01",
  years: ["1986"],
  flag_counts: {},
  clips: [
    {
      key: "c1.mp4",
      tag: "T1 c01",
      tape: "t1",
      index: 1,
      relpath: "by_year/1986/1986-01-01 - Hi (T1 c01).mp4",
      filename: "1986-01-01 - Hi (T1 c01).mp4",
      year: "1986",
      day: "1986-01-01",
      time: "12:00",
      flags: [],
      override: false,
      summary: "Hi",
      scene: "",
      title_text: "",
      duration: 10,
    },
  ],
};

test("clipStreamUrl returns null in native mode (never file://) and encodes loopback URL", () => {
  const clip = SAMPLE_LIB.clips[0];
  const nativeUrl = clipStreamUrl(clip, {
    reviewToken: null,
    categorizedDir: "/work/categorized/run-01",
  });
  assert.equal(nativeUrl, null);
  const loopbackUrl = clipStreamUrl(clip, {
    reviewToken: "tok123",
    categorizedDir: "/work/categorized/run-01",
  });
  assert.equal(
    loopbackUrl,
    `/api/clip?path=${encodeURIComponent(clip.relpath)}&token=tok123`,
  );
});

test("repeated year shifts on the same clip are cumulative", () => {
  const state = createLibraryState(SAMPLE_LIB);
  assert.equal(stageYearShift(state, ["c1.mp4"], 2).ok, true);
  assert.equal(stageYearShift(state, ["c1.mp4"], 1).ok, true);
  assert.deepEqual(state.shifts, ["T1 c01:+3"]);
  // Canceling back to 0 removes the shift entry.
  assert.equal(stageYearShift(state, ["c1.mp4"], -3).ok, true);
  assert.deepEqual(state.shifts, []);
});

test("formatCompileSummary surfaces all skipped reasons", () => {
  const res = formatCompileSummary({
    passed: 1,
    failed: 0,
    skipped_undated: 1,
    skipped_count: 3,
    skipped_by_reason: { undated: 1, "missing-file": 2 },
    out_dir: "/work/out",
    units: [],
  });
  assert.match(res.text, /1 undated/);
  assert.match(res.text, /2 missing-file/);
});

test("render.js disables timestamp inputs on deleted or toggled-off boundaries", () => {
  function makeEl(tag) {
    return {
      tagName: tag.toUpperCase(),
      className: "",
      textContent: "",
      value: "",
      type: "",
      disabled: false,
      children: [],
      attrs: {},
      classList: {
        set: new Set(),
        add(c) {
          this.set.add(c);
        },
        remove(c) {
          this.set.delete(c);
        },
        toggle(c, on) {
          if (on) this.set.add(c);
          else this.set.delete(c);
        },
        contains(c) {
          return this.set.has(c);
        },
      },
      setAttribute(k, v) {
        this.attrs[k] = v;
      },
      append(...nodes) {
        this.children.push(...nodes);
      },
      appendChild(node) {
        this.children.push(node);
      },
      replaceChildren(...nodes) {
        this.children = [...nodes];
      },
      addEventListener() {},
    };
  }
  const origDoc = globalThis.document;
  globalThis.document = /** @type {any} */ ({ createElement: makeEl });
  try {
    const state = createReviewState({
      run_dir: "/work/run-01",
      slug: "tape",
      tape: { name: "tape.mp4", duration_clock: "00:01:00" },
      clips: [],
      boundaries: [
        { index: 0, start: 10, end: 10, start_clock: "00:00:10", end_clock: "00:00:10", kind: "cut", confidence: "high", reason: "cut" },
        { index: 1, start: 20, end: 20, start_clock: "00:00:20", end_clock: "00:00:20", kind: "cut", confidence: "high", reason: "cut" },
      ],
      rejected: [],
      dropped: [],
    });
    deleteBoundarySelection(state, 0);
    toggleBoundarySelection(state, 1);
    const els = {
      summary: makeEl("p"),
      cutBar: makeEl("section"),
      clipsSection: makeEl("section"),
      clipsBody: makeEl("tbody"),
      boundariesSection: makeEl("section"),
      boundariesList: makeEl("div"),
      rejectedSection: makeEl("section"),
      rejectedList: makeEl("div"),
      applyEditsBtn: makeEl("button"),
    };
    renderReviewView(els, state, false, () => {});
    const card0Inputs = els.boundariesList.children[0].children[3].children;
    const card1Inputs = els.boundariesList.children[1].children[3].children;
    assert.equal(card0Inputs[0].disabled, true);
    assert.equal(card0Inputs[1].disabled, true);
    assert.equal(card1Inputs[0].disabled, true);
    assert.equal(card1Inputs[1].disabled, true);
  } finally {
    globalThis.document = origDoc;
  }
});

test("HTML has chapters checkbox + renamed overlay label; CSS has .error; check-manifest updated", () => {
  const html = fs.readFileSync(path.join(WEB_DIR, "index.html"), "utf8");
  assert.match(html, /id="lib-compile-chapters"/);
  assert.match(html, /None \(straight cuts\)/);
  assert.doesNotMatch(html, /Chapters only/);

  const css = fs.readFileSync(path.join(WEB_DIR, "css", "app.css"), "utf8");
  assert.match(css, /(^|\n)\.error\s*\{/);

  const manifestSample = fs.readFileSync(
    path.resolve(WEB_DIR, "..", "samples", "check-manifest.txt"),
    "utf8",
  );
  for (const act of [
    "load-library",
    "preview-recategorize",
    "apply-recategorize",
    "compile-library",
  ]) {
    assert.match(manifestSample, new RegExp(act));
  }
});
