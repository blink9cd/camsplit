import assert from "node:assert/strict";
import test from "node:test";

/** @param {string} id */
function makeElement(id) {
  /** @type {Set<string>} */
  const classes = new Set();
  /** @type {Map<string, Array<() => any>>} */
  const listeners = new Map();
  /** @type {any[]} */
  const children = [];
  return {
    id,
    disabled: false,
    readOnly: false,
    open: false,
    value: "",
    checked: false,
    textContent: "",
    className: "",
    children,
    classList: {
      add: (/** @type {string[]} */ ...names) => names.forEach((n) => classes.add(n)),
      remove: (/** @type {string[]} */ ...names) => names.forEach((n) => classes.delete(n)),
      contains: (/** @type {string} */ n) => classes.has(n),
      toggle: (/** @type {string} */ n, /** @type {boolean | undefined} */ force) => {
        if (force === undefined) {
          if (classes.has(n)) {
            classes.delete(n);
            return false;
          }
          classes.add(n);
          return true;
        }
        if (force) classes.add(n);
        else classes.delete(n);
        return force;
      },
    },
    addEventListener: (/** @type {string} */ event, /** @type {() => any} */ fn) => {
      const list = listeners.get(event) || [];
      list.push(fn);
      listeners.set(event, list);
    },
    click: () => {
      for (const fn of listeners.get("click") || []) {
        fn();
      }
    },
    replaceChildren: () => {
      children.length = 0;
    },
    append: (/** @type {any[]} */ ...nodes) => children.push(...nodes),
    appendChild: (/** @type {any} */ node) => children.push(node),
    setAttribute: () => {},
    focus: () => {},
  };
}

test("CAM-P06/P08/P09/P10: dismiss banner, manual cut, choose-tape in loopback, preserve setup failure banner", async () => {
  const ids = [
    "run-summary",
    "status-banner",
    "status-banner-text",
    "btn-banner-dismiss",
    "paths-section",
    "opt-work",
    "opt-whisper",
    "opt-vad",
    "opt-ollama",
    "opt-caption",
    "opt-keep-dest",
    "btn-pick-work",
    "btn-pick-whisper",
    "btn-pick-vad",
    "btn-pick-ollama",
    "btn-pick-keep-dest",
    "doctor-panel",
    "doctor-list",
    "btn-doctor-fix-models",
    "btn-doctor-recheck",
    "btn-open-run",
    "btn-doctor",
    "btn-setup-models",
    "btn-cancel",
    "btn-close-review",
    "btn-pick-tape",
    "cut-bar",
    "clips-section",
    "clips-tbody",
    "boundaries-section",
    "boundaries-list",
    "manual-cuts-list",
    "manual-cut-input",
    "btn-add-cut",
    "rejected-section",
    "rejected-list",
    "dropped-section",
    "dropped-list",
    "btn-apply-edits",
    "btn-cut",
    "btn-reveal-clips",
    "clean-mode-select",
    "cut-categorize-toggle",
    "btn-clean-clips",
    "btn-categorize-clips",
    "btn-replan-run",
    "btn-compare-video",
    "btn-compare-audio",
    "btn-keep-outputs",
    "tape-path",
    "crf-input",
    "preset-select",
    "bitrate-input",
    "btn-doctor-close",
  ];
  /** @type {Record<string, ReturnType<typeof makeElement>>} */
  const elements = {};
  for (const id of ids) elements[id] = makeElement(id);
  elements["crf-input"].value = "18";
  elements["preset-select"].value = "medium";
  elements["bitrate-input"].value = "192k";
  elements["clean-mode-select"].value = "off";

  /** @type {Record<string, string>} */
  const metas = {
    "camsplit-review-token": "tok-parity",
    "camsplit-review-run": "/work/run-01",
    "camsplit-review-tape": "/tapes/old.mp4",
  };
  /** @type {Array<{url: string, body: any, resolve: (v: any) => void}>} */
  const pending = [];

  globalThis.window = /** @type {any} */ ({});
  globalThis.document = /** @type {any} */ ({
    getElementById: (/** @type {string} */ id) => elements[id] || null,
    querySelector: (/** @type {string} */ sel) => {
      const m = /^meta\[name="([^"]+)"\]$/.exec(sel);
      return m && metas[m[1]] ? { getAttribute: () => metas[m[1]] } : null;
    },
    createElement: (/** @type {string} */ tag) => makeElement(tag),
  });
  globalThis.fetch = /** @type {any} */ (
    (/** @type {string} */ url, /** @type {any} */ opts) =>
      new Promise((resolve) => {
        const body = opts && opts.body ? JSON.parse(String(opts.body)) : {};
        pending.push({ url, body, resolve });
      })
  );

  await import("../js/main.js?parity=1");
  await new Promise((r) => setTimeout(r, 0));

  // Complete initial load-run.
  const load = pending.shift();
  assert.ok(load && load.body.action === "load-run");
  load.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: load.body.id,
      ok: true,
      reply: {
        exit: 0,
        result: {
          run_dir: "/work/run-01",
          slug: "tape",
          tape: { name: "old.mp4", duration_clock: "00:00:20" },
          clips: [{ index: 1, start_clock: "0", end_clock: "20", duration_clock: "20", trim_head: 0, trim_tail: 0, flags: [] }],
          boundaries: [],
          rejected: [],
          dropped: [],
        },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));

  // CAM-P06: Dismiss banner clears text, error class, and hides banner.
  assert.equal(elements["status-banner"].classList.contains("hidden"), false);
  elements["btn-banner-dismiss"].click();
  assert.equal(elements["status-banner"].classList.contains("hidden"), true);
  assert.equal(elements["status-banner-text"].textContent, "");
  // CAM-P04/P09: Without camsplit-review-keep-dest meta, Keep Outputs stays hidden in loopback.
  assert.equal(elements["btn-keep-outputs"].classList.contains("hidden"), true);

  // CAM-P08: btn-pick-tape stays visible in loopback mode and calls choose-tape.
  assert.equal(elements["btn-pick-tape"].classList.contains("hidden"), false);
  elements["btn-pick-tape"].click();
  await new Promise((r) => setTimeout(r, 0));
  const pick = pending.shift();
  assert.ok(pick && pick.body.action === "choose-tape");
  pick.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: pick.body.id,
      ok: true,
      reply: { exit: 0, report: "", result: { path: "/tapes/moved.mp4" } },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(elements["tape-path"].value, "/tapes/moved.mp4");

  // CAM-P08: Invalid then valid manual cut stages a cut chip.
  elements["manual-cut-input"].value = "bad";
  elements["btn-add-cut"].click();
  assert.match(elements["status-banner-text"].textContent, /seconds or HH:MM:SS/);
  elements["manual-cut-input"].value = "00:00:12.500";
  elements["btn-add-cut"].click();
  assert.equal(elements["manual-cuts-list"].children.length, 1);

  // CAM-P09: Open doctor panel, then run Setup Models returning exit 1; failure banner stays!
  elements["doctor-panel"].classList.remove("hidden");
  elements["btn-setup-models"].click();
  await new Promise((r) => setTimeout(r, 0));
  const setup = pending.shift();
  assert.ok(setup && setup.body.action === "setup-models");
  setup.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: setup.body.id,
      ok: true,
      reply: { exit: 1, report: "SHA-256 verification failed for model.bin", result: { ready: 0, failed: 1 } },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  const doc = pending.shift();
  assert.ok(doc && doc.body.action === "doctor");
  doc.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: doc.body.id,
      ok: true,
      reply: {
        exit: 0,
        result: { checks: [{ label: "Whisper", status: "warn", detail: "missing", fix_action: "setup-models" }] },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.match(elements["status-banner-text"].textContent, /SHA-256 verification failed/);
  assert.equal(elements["status-banner"].classList.contains("error"), true);

  // CAM-P10: recent-missing surfaces a clear message pointing to Open Run Folder.
  globalThis.window.pageApp.receive({ event: "recent-missing", path: "/old/run" });
  assert.match(elements["status-banner-text"].textContent, /Open Run Folder/);

  // CAM-P04: Loopback replan click in main.js keeps success banner and does not call load-run.
  elements["btn-replan-run"].click();
  await new Promise((r) => setTimeout(r, 0));
  const replan = pending.shift();
  assert.ok(replan && replan.body.action === "replan-run");
  replan.resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: replan.body.id,
      ok: true,
      reply: { exit: 0, report: "Replanned into run-02\n", result: { run_dir: "/work/run-02" } },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(pending.length, 0);
  assert.match(elements["status-banner-text"].textContent, /Replanned into run-02/);
  assert.match(elements["status-banner-text"].textContent, /Re-open Review/);
});
