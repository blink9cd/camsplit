import assert from "node:assert/strict";
import test from "node:test";

/**
 * Create a minimal fake DOM element supporting classList, listeners, and textContent.
 * @param {string} id
 */
function makeElement(id) {
  const classes = new Set();
  /** @type {Map<string, Array<() => void>>} */
  const listeners = new Map();
  return {
    id,
    disabled: false,
    readOnly: false,
    value: "",
    textContent: "",
    classList: {
      add: (...names) => names.forEach((n) => classes.add(n)),
      remove: (...names) => names.forEach((n) => classes.delete(n)),
      contains: (n) => classes.has(n),
      toggle: (n, force) => {
        if (force === undefined) {
          if (classes.has(n)) {
            classes.delete(n);
            return false;
          }
          classes.add(n);
          return true;
        }
        if (force) {
          classes.add(n);
          return true;
        }
        classes.delete(n);
        return false;
      },
    },
    addEventListener: (event, fn) => {
      const list = listeners.get(event) || [];
      list.push(fn);
      listeners.set(event, list);
    },
    click: () => {
      for (const fn of listeners.get("click") || []) {
        fn();
      }
    },
    replaceChildren: () => {},
    append: () => {},
    appendChild: () => {},
    setAttribute: () => {},
    focus: () => {},
  };
}

test("CAM-06: loopback browser hides cancel/reveal buttons and surfaces saveEdits warnings", async () => {
  const ids = [
    "run-summary",
    "status-banner",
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
    "rejected-section",
    "rejected-list",
    "btn-apply-edits",
    "btn-cut",
    "btn-reveal-clips",
    "tape-path",
    "crf-input",
    "preset-select",
    "bitrate-input",
    "btn-doctor-close",
  ];
  /** @type {Record<string, ReturnType<typeof makeElement>>} */
  const elements = {};
  for (const id of ids) {
    elements[id] = makeElement(id);
  }
  elements["crf-input"].value = "18";
  elements["preset-select"].value = "medium";
  elements["bitrate-input"].value = "192k";

  /** @type {Record<string, string>} */
  const metas = {
    "camsplit-review-token": "tok-loopback",
    "camsplit-review-run": "/work/run-01",
    "camsplit-review-tape": "/tapes/tape.mp4",
  };

  /** @type {Array<{url: string, body: any, resolve: (v: any) => void}>} */
  const pendingFetches = [];

  /** @type {Array<ReturnType<typeof makeElement>>} */
  const createdButtons = [];

  globalThis.window = /** @type {any} */ ({});
  globalThis.document = /** @type {any} */ ({
    getElementById: (id) => elements[id] || null,
    querySelector: (sel) => {
      const m = /^meta\[name="([^"]+)"\]$/.exec(sel);
      if (m && metas[m[1]]) {
        return { getAttribute: () => metas[m[1]] };
      }
      return null;
    },
    createElement: (tag) => {
      const el = makeElement(String(tag));
      if (tag === "button") {
        createdButtons.push(el);
      }
      return el;
    },
  });
  globalThis.fetch = /** @type {any} */ (
    (url, opts) =>
      new Promise((resolve, reject) => {
        const parsed = opts && opts.body ? JSON.parse(String(opts.body)) : {};
        pendingFetches.push({ url: String(url), body: parsed, resolve, reject });
      })
  );

  await import("../js/main.js");
  await new Promise((r) => setTimeout(r, 0));

  // Complete initial load-run.
  assert.equal(pendingFetches.length, 1);
  assert.equal(pendingFetches[0].body.action, "load-run");
  const loadId = pendingFetches[0].body.id;
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: loadId,
      ok: true,
      reply: {
        exit: 0,
        result: {
          run_dir: "/work/run-01",
          slug: "tape",
          tape: { name: "tape.mp4", duration_clock: "00:00:20" },
          clips: [
            {
              index: 1,
              start_clock: "00:00:00",
              end_clock: "00:00:10",
              duration_clock: "00:00:10",
              flags: [],
            },
          ],
          boundaries: [
            {
              index: 0,
              start_clock: "00:00:10",
              end_clock: "00:00:10",
              kind: "cut",
              confidence: "high",
              reason: "r",
            },
          ],
          rejected: [],
        },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));

  // Trigger cut in loopback mode: btn-cancel must stay hidden while busy!
  elements["btn-cut"].click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(
    elements["btn-cancel"].classList.contains("hidden"),
    true,
    "btn-cancel must stay hidden in loopback browser mode",
  );

  // Complete cut-plan: btn-reveal-clips must stay hidden!
  assert.equal(pendingFetches.length, 1);
  assert.equal(pendingFetches[0].body.action, "cut-plan");
  const cutId = pendingFetches[0].body.id;
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: cutId,
      ok: true,
      reply: {
        exit: 0,
        result: { clips_dir: "/work/run-01/clips", clip_count: 1 },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(
    elements["btn-reveal-clips"].classList.contains("hidden"),
    true,
    "btn-reveal-clips must stay hidden in loopback browser mode",
  );

  // Mark boundary for deletion, save edits, and verify reply.warnings is displayed.
  const delBtn = createdButtons.find((b) => b.textContent === "Delete");
  assert.ok(delBtn, "Delete button should be rendered");
  delBtn.click();
  elements["btn-apply-edits"].click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(pendingFetches.length, 1);
  assert.equal(pendingFetches[0].body.action, "update-plan");
  const updateId = pendingFetches[0].body.id;
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: updateId,
      ok: true,
      reply: {
        exit: 0,
        warnings: ["thumbnails not updated: disk full"],
        result: {
          run_dir: "/work/run-01",
          slug: "tape",
          tape: { name: "tape.mp4", duration_clock: "00:00:20" },
          clips: [
            {
              index: 1,
              start_clock: "00:00:00",
              end_clock: "00:00:20",
              duration_clock: "00:00:20",
              flags: [],
            },
          ],
          boundaries: [
            {
              index: 0,
              start_clock: "00:00:15",
              end_clock: "00:00:15",
              kind: "cut",
              confidence: "high",
              reason: "r2",
            },
          ],
          rejected: [],
        },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.match(elements["status-banner"].textContent, /thumbnails not updated: disk full/);
  assert.equal(elements["status-banner"].classList.contains("error"), true);

  // Trigger runCut() with a pending edit whose saveEdits() returns a warning:
  // both the in-progress cutting banner and final completion banner must keep the warning.
  const delBtn2 = createdButtons.filter((b) => b.textContent === "Delete").pop();
  assert.ok(delBtn2, "Second Delete button should be rendered");
  delBtn2.click();
  elements["btn-cut"].click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(pendingFetches.length, 1);
  assert.equal(pendingFetches[0].body.action, "update-plan");
  const updateId2 = pendingFetches[0].body.id;
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: updateId2,
      ok: true,
      reply: {
        exit: 0,
        warnings: ["thumbnails not updated: read-only dir"],
        result: {
          run_dir: "/work/run-01",
          slug: "tape",
          tape: { name: "tape.mp4", duration_clock: "00:00:20" },
          clips: [
            {
              index: 1,
              start_clock: "00:00:00",
              end_clock: "00:00:20",
              duration_clock: "00:00:20",
              flags: [],
            },
          ],
          boundaries: [
            {
              index: 0,
              start_clock: "00:00:12",
              end_clock: "00:00:12",
              kind: "cut",
              confidence: "high",
              reason: "r2b",
            },
          ],
          rejected: [],
        },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.match(elements["status-banner"].textContent, /Cutting clips/);
  assert.match(
    elements["status-banner"].textContent,
    /thumbnails not updated: read-only dir/,
  );
  assert.equal(elements["status-banner"].classList.contains("error"), true);

  assert.equal(pendingFetches.length, 1);
  assert.equal(pendingFetches[0].body.action, "cut-plan");
  const cutId2 = pendingFetches[0].body.id;
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: cutId2,
      ok: true,
      reply: {
        exit: 0,
        result: { clips_dir: "/work/run-01/clips-2", clip_count: 1 },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.match(elements["status-banner"].textContent, /Cut 1 clips into/);
  assert.match(
    elements["status-banner"].textContent,
    /thumbnails not updated: read-only dir/,
  );
  assert.equal(elements["status-banner"].classList.contains("error"), true);

  // Trigger another cut where cut-plan fails (exit != 0): warnSuffix must persist.
  const delBtn3 = createdButtons.filter((b) => b.textContent === "Delete").pop();
  assert.ok(delBtn3, "Third Delete button should be rendered");
  delBtn3.click();
  elements["btn-cut"].click();
  await new Promise((r) => setTimeout(r, 10));
  const updateId3 = pendingFetches[0].body.id;
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: updateId3,
      ok: true,
      reply: {
        exit: 0,
        warnings: ["thumbnails not updated: disk full"],
        result: {
          run_dir: "/work/run-01",
          slug: "tape",
          tape: { name: "tape.mp4", duration_clock: "00:00:20" },
          clips: [
            {
              index: 1,
              start_clock: "00:00:00",
              end_clock: "00:00:20",
              duration_clock: "00:00:20",
              flags: [],
            },
          ],
          boundaries: [
            {
              index: 0,
              start_clock: "00:00:10",
              end_clock: "00:00:10",
              kind: "cut",
              confidence: "high",
              reason: "r3",
            },
          ],
          rejected: [],
        },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  const cutId3 = pendingFetches[0].body.id;
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: cutId3,
      ok: true,
      reply: { exit: 1, report: "ffmpeg exited 1" },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  assert.match(elements["status-banner"].textContent, /ffmpeg exited 1/);
  assert.match(
    elements["status-banner"].textContent,
    /thumbnails not updated: disk full/,
  );
  assert.equal(elements["status-banner"].classList.contains("error"), true);

  // Trigger another cut where cut-plan throws: warnSuffix must persist.
  const delBtn4 = createdButtons.filter((b) => b.textContent === "Delete").pop();
  assert.ok(delBtn4, "Fourth Delete button should be rendered");
  delBtn4.click();
  elements["btn-cut"].click();
  await new Promise((r) => setTimeout(r, 10));
  const updateId4 = pendingFetches[0].body.id;
  pendingFetches.shift().resolve({
    ok: true,
    status: 200,
    json: async () => ({
      id: updateId4,
      ok: true,
      reply: {
        exit: 0,
        warnings: ["thumbnails not updated: permission denied"],
        result: {
          run_dir: "/work/run-01",
          slug: "tape",
          tape: { name: "tape.mp4", duration_clock: "00:00:20" },
          clips: [
            {
              index: 1,
              start_clock: "00:00:00",
              end_clock: "00:00:20",
              duration_clock: "00:00:20",
              flags: [],
            },
          ],
          boundaries: [],
          rejected: [],
        },
      },
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  pendingFetches.shift().reject(new Error("bridge disconnected"));
  await new Promise((r) => setTimeout(r, 10));
  assert.match(elements["status-banner"].textContent, /bridge disconnected/);
  assert.match(
    elements["status-banner"].textContent,
    /thumbnails not updated: permission denied/,
  );
  assert.equal(elements["status-banner"].classList.contains("error"), true);
});
