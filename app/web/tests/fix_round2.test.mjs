import assert from "node:assert/strict";
import test from "node:test";

import { initLibraryController } from "../js/library.js";

/** @param {string} tag */
function makeEl(tag) {
  /** @type {Set<string>} */
  const classes = new Set();
  /** @type {Map<string, Array<() => any>>} */
  const listeners = new Map();
  /** @type {any[]} */
  const children = [];
  return {
    tagName: tag.toUpperCase(),
    value: "",
    type: "",
    checked: false,
    disabled: false,
    textContent: "",
    src: "",
    paused: false,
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
    pause() {
      this.paused = true;
    },
    removeAttribute(attr) {
      if (attr === "src") {
        this.src = "";
      }
    },
    replaceChildren() {
      children.length = 0;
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

function makeFakeDom() {
  /** @type {Record<string, any>} */
  const byId = {
    "tab-cut-review": makeEl("button"),
    "tab-library": makeEl("button"),
    "cut-review-view": makeEl("section"),
    "library-view": makeEl("section"),
    "lib-dir-input": makeEl("input"),
    "btn-lib-choose": makeEl("button"),
    "btn-lib-load": makeEl("button"),
    "lib-filter-year": Object.assign(makeEl("select"), { value: "all" }),
    "lib-filter-flag": Object.assign(makeEl("select"), { value: "all" }),
    "lib-filter-search": makeEl("input"),
    "lib-select-all": makeEl("input"),
    "lib-clips-tbody": makeEl("tbody"),
    "lib-video": makeEl("video"),
    "lib-native-preview": makeEl("div"),
    "btn-lib-reveal-clip": makeEl("button"),
    "lib-detail-summary": makeEl("div"),
    "lib-edit-day": makeEl("input"),
    "lib-edit-time": makeEl("input"),
    "lib-edit-undated": makeEl("input"),
    "btn-lib-stage-date": makeEl("button"),
    "lib-shift-years": makeEl("input"),
    "btn-lib-stage-shift": makeEl("button"),
    "btn-lib-clear-staged": makeEl("button"),
    "btn-lib-preview": makeEl("button"),
    "btn-lib-apply": makeEl("button"),
    "lib-staged-count": makeEl("span"),
    "lib-preview-list": makeEl("ul"),
    "lib-compile-day": Object.assign(makeEl("input"), { checked: true }),
    "lib-compile-month": makeEl("input"),
    "lib-compile-year": makeEl("input"),
    "lib-compile-overlay": Object.assign(makeEl("select"), { value: "date-card" }),
    "lib-compile-chapters": Object.assign(makeEl("input"), { checked: true }),
    "lib-compile-year-filter": makeEl("select"),
    "btn-lib-compile": makeEl("button"),
    "btn-lib-compile-cancel": makeEl("button"),
    "lib-compile-status": makeEl("div"),
    "lib-compile-errors": makeEl("ul"),
  };
  const fakeDoc = {
    getElementById: (/** @type {string} */ id) => byId[id] || null,
    createElement: (/** @type {string} */ tag) => makeEl(tag),
  };
  return { byId, fakeDoc };
}

const LIB_PAYLOAD = {
  categorized_dir: "/work/categorized/run-01",
  years: ["1995"],
  flag_counts: {},
  clips: [
    {
      key: "c1.mp4",
      tag: "T1 c01",
      tape: "t1",
      index: 1,
      relpath: "by_year/1995/c1.mp4",
      filename: "c1.mp4",
      year: "1995",
      day: "1995-05-01",
      time: "12:00",
      flags: [],
      override: false,
      summary: "Picnic",
      scene: "Park",
      title_text: "",
      duration: 5,
    },
  ],
};

test("apply-recategorize resets editor UI so video src and inputs do not stay stale", async () => {
  const { byId, fakeDoc } = makeFakeDom();
  const prevDoc = globalThis.document;
  globalThis.document = /** @type {any} */ (fakeDoc);
  try {
    /** @type {string[]} */
    const banners = [];
    const bridge = {
      /** @param {string} action */
      call: async (action) => {
        if (action === "load-library") {
          return { exit: 0, report: "", result: LIB_PAYLOAD };
        }
        if (action === "apply-recategorize") {
          return {
            exit: 0,
            report: "",
            result: {
              changes: [
                { old_relpath: "by_year/1995/c1.mp4", new_relpath: "by_year/1999/c1.mp4" },
              ],
              library: {
                ...LIB_PAYLOAD,
                years: ["1999"],
                clips: [
                  {
                    ...LIB_PAYLOAD.clips[0],
                    relpath: "by_year/1999/c1.mp4",
                    year: "1999",
                    day: "1999-01-01",
                  },
                ],
              },
            },
          };
        }
        return { exit: 0, report: "", result: {} };
      },
    };
    initLibraryController({
      bridge,
      showBanner: (msg) => banners.push(msg),
      reviewToken: "tok",
      isLoopback: true,
      confirmApply: () => true,
    });
    byId["lib-dir-input"].value = "/work/categorized/run-01";
    await byId["btn-lib-load"].trigger("click");
    await new Promise((r) => setTimeout(r, 10));
    // Click clip cell to select preview clip.
    await byId["lib-clips-tbody"].children[0].children[1].trigger("click");
    assert.match(byId["lib-video"].src, /by_year%2F1995%2Fc1\.mp4/);
    assert.equal(byId["lib-edit-day"].value, "1995-05-01");
    assert.equal(byId["btn-lib-reveal-clip"].disabled, false);

    // Stage an override and apply.
    byId["lib-edit-day"].value = "1999-01-01";
    await byId["btn-lib-stage-date"].trigger("click");
    await byId["btn-lib-apply"].trigger("click");
    await new Promise((r) => setTimeout(r, 10));

    assert.equal(byId["lib-video"].src, "");
    assert.equal(byId["lib-edit-day"].value, "");
    assert.equal(byId["btn-lib-reveal-clip"].disabled, true);
  } finally {
    globalThis.document = prevDoc;
  }
});

test("stopPolling prevents closed-server poll error from overwriting stop banner", async () => {
  const { byId, fakeDoc } = makeFakeDom();
  const prevDoc = globalThis.document;
  globalThis.document = /** @type {any} */ (fakeDoc);
  try {
    /** @type {string[]} */
    const banners = [];
    /** @type {(() => void) | null} */
    let rejectPoll = null;
    const bridge = {
      /** @param {string} action */
      call: async (action) => {
        if (action === "load-library") {
          return { exit: 0, report: "", result: LIB_PAYLOAD };
        }
        if (action === "compile-library") {
          return { exit: 0, report: "", result: { ok: true, async: true, running: true } };
        }
        if (action === "compile-status") {
          return new Promise((_res, rej) => {
            rejectPoll = () => rej(new Error("HTTP 503"));
          });
        }
        return { exit: 0, report: "", result: {} };
      },
    };
    const ctrl = initLibraryController({
      bridge,
      showBanner: (msg) => banners.push(msg),
      reviewToken: "tok",
      isLoopback: true,
    });
    assert.equal(typeof ctrl?.stopPolling, "function");
    byId["lib-dir-input"].value = "/work/categorized/run-01";
    await byId["btn-lib-load"].trigger("click");

    const compilePromise = byId["btn-lib-compile"].trigger("click");
    await new Promise((r) => setTimeout(r, 600));
    ctrl?.stopPolling();
    banners.push("Review server stopped. You can close this tab.");
    if (rejectPoll) {
      /** @type {() => void} */ (rejectPoll)();
    }
    await compilePromise;
    assert.equal(banners[banners.length - 1], "Review server stopped. You can close this tab.");
  } finally {
    globalThis.document = prevDoc;
  }
});
