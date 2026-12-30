import test from "node:test";
import assert from "node:assert/strict";

import { createDockApp } from "../js/app.js";
import { createFakeDocument } from "./fake_dom.mjs";

function makeAppDom() {
  const doc = createFakeDocument();
  const ids = [
    ["app-title", "h1"],
    ["global-actions", "div"],
    ["btn-settings", "button"],
    ["banner", "div"],
    ["banner-text", "p"],
    ["banner-dismiss", "button"],
    ["run-list", "aside"],
    ["run-pane", "section"],
    ["settings-view", "section"],
    ["confirm-dialog", "dialog"],
    ["confirm-text", "p"],
    ["confirm-ok", "button"],
    ["confirm-cancel", "button"],
  ];
  for (const [id, tag] of ids) {
    const el = doc.createElement(tag);
    if (id === "banner" || id === "settings-view") {
      el.hidden = true;
    }
    doc.registerId(id, el);
  }
  return doc;
}

function makeMockBridge(overrides = {}) {
  const calls = [];
  const listeners = new Set();
  const bridge = {
    calls,
    emit(evt) {
      for (const fn of listeners) {
        fn(evt);
      }
    },
    onEvent(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    postDroppedFiles(files) {
      calls.push(["postDroppedFiles", files]);
      return true;
    },
    async getManifestUi() {
      calls.push(["getManifestUi"]);
      return {
        display_name: "Tagsmith",
        accepts: { folders: true, extensions: [".mp3"] },
        actions: [
          { name: "run", label: "Fix album", offered_on: ["run"] },
          {
            name: "use-track-cover",
            label: "Use track cover",
            offered_on: ["run"],
            pick_file: { extensions: ["mp3"], prompt: "Pick track", in_item: true },
            confirm: "Use {file_name} for {item_name}?",
          },
          {
            name: "plain-pick",
            label: "Plain pick",
            offered_on: ["run"],
            pick_file: { extensions: ["png"] },
          },
        ],
        global_actions: [
          { name: "doctor", label: "Doctor" },
          { name: "sweep", label: "Sweep", confirm: "Sweep all?" },
        ],
        settings: [
          { key: "library_path", label: "Library", group: "Library", kind: "folder" },
          { key: "script", label: "Script", group: "Library", kind: "file" },
        ],
        settings_values: { library_path: "C:\\Music" },
        collapsed_groups: [],
        secrets: [{ id: "discogs_token", label: "Discogs" }],
        toml_switches: [{ id: "source_apple", label: "Apple", default: true }],
        toml_switch_values: { source_apple: true },
        app: { choose_label: "Add MP3s…", cover: { row_thumbnail: true, show_squareness: true } },
        notifications_allowed: true,
      };
    },
    async getStatus(opts) {
      calls.push(["getStatus", opts]);
      return {
        running: { job_id: "r1", item: "C:\\Music\\Album1", action: "run" },
        waiting: [{ job_id: "w1", item: "C:\\Music\\Album2", action: "run" }],
        history: [{ job_id: "h1", item: "C:\\Music\\Album0", action: "run", exit_code: 0, summary: "Done" }],
        cover_preview: { data_url: "data:image/png;base64,AA", width: 500, height: 500, square: true },
        selected_record: null,
        picture_previews: [],
        media_previews: null,
      };
    },
    async enqueue(paths, opts) {
      calls.push(["enqueue", paths, opts]);
      return { job_ids: ["h1"], refused: [] };
    },
    async runGlobal(action) {
      calls.push(["runGlobal", action]);
      return { job_id: "g1" };
    },
    async stop(id) {
      calls.push(["stop", id]);
      return { result: "stopped" };
    },
    async remove(id) {
      calls.push(["remove", id]);
      return { removed: true };
    },
    async forget(opts) {
      calls.push(["forget", opts]);
      return { removed: 1 };
    },
    async saveSettings(values) {
      calls.push(["saveSettings", values]);
      return { values };
    },
    async saveTomlSwitches(values) {
      calls.push(["saveTomlSwitches", values]);
      return { values };
    },
    async setNotifications(allowed) {
      calls.push(["setNotifications", allowed]);
      return { allowed };
    },
    async chooseFile(opts) {
      calls.push(["chooseFile", opts]);
      return opts?.multiple ? ["C:\\Music\\01.mp3"] : "C:\\Music\\Album1\\01.mp3";
    },
    async chooseFolder(opts) {
      calls.push(["chooseFolder", opts]);
      return "C:\\Music\\Album3";
    },
    async reveal(path) {
      calls.push(["reveal", path]);
      return {};
    },
    async secretStatus(id) {
      calls.push(["secretStatus", id]);
      return { id, configured: true };
    },
    async openSecretSheet(id, opts) {
      calls.push(["openSecretSheet", id, opts]);
      return { id, configured: !opts?.clear };
    },
    ...overrides,
  };
  return bridge;
}

const flush = () => new Promise((r) => setTimeout(r, 15));

test("app: full lifecycle, global actions, pick_file/confirm, queue controls, settings, and events", async () => {
  const doc = makeAppDom();
  const winListeners = new Map();
  const win = {
    addEventListener(type, fn) {
      winListeners.set(type, fn);
    },
  };
  const bridge = makeMockBridge();
  const app = createDockApp(win, doc, bridge);
  await app.start();

  assert.equal(doc.getElementById("app-title").textContent, "Tagsmith");

  // Trigger global action without confirm & with confirm (cancel then ok)
  const globalBtns = doc.getElementById("global-actions").querySelectorAll("button");
  globalBtns[0].click();
  await flush();
  assert.ok(bridge.calls.some((c) => c[0] === "runGlobal" && c[1] === "doctor"));

  globalBtns[1].click();
  await flush();
  doc.getElementById("confirm-cancel").onclick();
  await flush();
  assert.equal(bridge.calls.filter((c) => c[0] === "runGlobal" && c[1] === "sweep").length, 0);

  globalBtns[1].click();
  await flush();
  doc.getElementById("confirm-ok").onclick();
  await flush();
  assert.equal(bridge.calls.filter((c) => c[0] === "runGlobal" && c[1] === "sweep").length, 1);

  // Dropzone, Add Files, Add Folder, Stop, Remove, Select, Forget, Clear History
  const listEl = doc.getElementById("run-list");
  listEl.querySelector(".dropzone").dispatchEvent({ type: "drop", dataTransfer: { files: ["f"] } });
  listEl.querySelector(".btn-add-files").click();
  await flush();
  listEl.querySelector(".btn-add-folder").click();
  await flush();
  listEl.querySelector(".btn-stop").click();
  await flush();
  listEl.querySelector(".btn-remove").click();
  await flush();
  listEl.querySelector(".history-row .job-row-main").click();
  await flush();
  listEl.querySelector(".btn-forget").click();
  await flush();
  listEl.querySelector(".btn-clear-history").click();
  await flush();

  // Pane Reveal + pick_file with in_item + confirm (ok & cancel) + plain pick_file
  const paneEl = doc.getElementById("run-pane");
  paneEl.querySelector(".btn-reveal").click();
  await flush();
  const actBtns = paneEl.querySelectorAll(".btn-action");
  actBtns[1].click();
  await flush();
  doc.getElementById("confirm-ok").onclick();
  await flush();
  assert.ok(
    bridge.calls.some(
      (c) => c[0] === "chooseFile" && c[1]?.initial_dir === "C:\\Music\\Album0",
    ),
  );

  // Cancel confirm on item action
  actBtns[1].click();
  await flush();
  doc.getElementById("confirm-cancel").onclick();
  await flush();

  // Plain pick_file with null return (canceled file picker)
  bridge.chooseFile = async () => null;
  actBtns[2].click();
  await flush();
  bridge.chooseFile = async () => "C:\\picked.py";

  // Settings view: open, browse folder/file, save settings, secret edit/clear, toml, notifications, close
  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  assert.equal(settingsEl.hidden, false);
  const browseBtns = settingsEl.querySelectorAll(".btn-browse");
  browseBtns[0].click();
  await flush();
  browseBtns[1].click();
  await flush();
  settingsEl.querySelector(".btn-save-settings").click();
  await flush();
  settingsEl.querySelector(".btn-secret-edit").click();
  await flush();
  settingsEl.querySelector(".btn-secret-clear").click();
  await flush();
  settingsEl.querySelector(".btn-save-toml").click();
  await flush();
  settingsEl.querySelector(".notif-checkbox").dispatchEvent({ type: "change" });
  await flush();
  settingsEl.querySelector(".btn-close-settings").click();
  assert.equal(settingsEl.hidden, true);

  // Host events: file-dropped (with refused), drop-rejected, focus-job, menu settings, window focus
  bridge.enqueue = async () => ({ job_ids: ["h1"], refused: ["bad.txt"] });
  bridge.emit({ event: "file-dropped", paths: ["C:\\x.mp3"] });
  await flush();
  assert.equal(doc.getElementById("banner").hidden, false);
  doc.getElementById("banner-dismiss").click();
  assert.equal(doc.getElementById("banner").hidden, true);

  bridge.emit({ event: "drop-rejected", reason: "UNC rejected" });
  assert.ok(doc.getElementById("banner-text").textContent.includes("UNC rejected"));
  bridge.emit({ event: "drop-rejected" });
  bridge.emit({ event: "focus-job", job_id: "h1" });
  await flush();
  bridge.emit({ event: "menu", item: "settings" });
  assert.equal(settingsEl.hidden, false);

  winListeners.get("focus")();
  await flush();

  // Error path in runSafe
  bridge.reveal = async () => {
    throw new Error("reveal failed");
  };
  paneEl.querySelector(".btn-reveal").click();
  await flush();
  assert.ok(doc.getElementById("banner-text").textContent.includes("reveal failed"));

  app.stopPolling();
  app.stopPolling();
});

test("app: minimal manifest, polling callback, and error/cancel branches", async () => {
  const doc = makeAppDom();
  let scheduledCb = null;
  const bridge = makeMockBridge({
    async getManifestUi() {
      return {
        accepts: { folders: true, extensions: [".lean"] },
        actions: [{ name: "run", label: "Check", offered_on: ["run"], confirm: "Run {item_name}?" }],
        global_actions: [{ name: "doc" }],
        settings: [{ key: "f", label: "F", group: "G", kind: "file" }],
        secrets: [{ id: "s1", label: "S1" }],
        toml_switches: [{ id: "t1", label: "T1", default: true }],
      };
    },
    async getStatus() {
      return { running: null, waiting: [], history: [{ job_id: "h1", item: "C:\\a.lean", action: "run", exit_code: 0 }] };
    },
    async chooseFile() {
      return [];
    },
    async chooseFolder() {
      return null;
    },
    async enqueue() {
      return { job_ids: [], refused: [] };
    },
    async runGlobal() {
      return {};
    },
    async stop() {
      throw new Error("");
    },
    async remove() {
      return null;
    },
    async forget() {
      return null;
    },
    async saveSettings() {
      return { ok: true };
    },
    async saveTomlSwitches() {
      return { ok: true };
    },
    async setNotifications() {
      return null;
    },
    async secretStatus() {
      return null;
    },
    async openSecretSheet() {
      return null;
    },
  });

  const app = createDockApp({}, doc, bridge, {
    scheduleFn(cb) {
      scheduledCb = cb;
      return 42;
    },
    cancelFn() {},
  });
  await app.start();
  assert.equal(doc.getElementById("app-title").textContent, "Dock");

  // Trigger scheduled poll callback once
  assert.equal(typeof scheduledCb, "function");
  scheduledCb();
  await flush();

  // Exercise null/empty branches
  doc.getElementById("global-actions").querySelector("button").click();
  await flush();
  const listEl = doc.getElementById("run-list");
  listEl.querySelector(".btn-add-files").click();
  await flush();
  listEl.querySelector(".btn-add-folder").click();
  await flush();
  listEl.querySelector(".btn-forget").click();
  await flush();

  // Open settings and trigger save/browse/secret/toml/notif with fallback/null replies
  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  settingsEl.querySelector(".btn-browse").click();
  await flush();
  settingsEl.querySelector(".btn-save-settings").click();
  await flush();
  settingsEl.querySelector(".btn-secret-edit").click();
  await flush();
  settingsEl.querySelector(".btn-save-toml").click();
  await flush();
  settingsEl.querySelector(".notif-checkbox").dispatchEvent({ type: "change" });
  await flush();

  // Trigger item action with confirm but without pick_file
  doc.getElementById("run-pane").querySelector(".btn-action").click();
  await flush();
  doc.getElementById("confirm-ok").onclick();
  await flush();

  // Trigger getStatus error + non-object error string in runSafe
  bridge.getStatus = async () => {
    throw "";
  };
  await app.refreshStatus();

  // Null manifest fallback render
  bridge.getManifestUi = async () => null;
  bridge.getStatus = async () => ({ running: null, waiting: null, history: null });
  await app.start();
  app.stopPolling();
});

test("app: dialog Escape cancel, settings_error banner, and refreshStatus concurrency/busy guard", async () => {
  const doc = makeAppDom();
  let statusCalls = 0;
  let releasePoll = null;
  let failBusy = false;

  const bridge = makeMockBridge({
    async getManifestUi() {
      return {
        display_name: "Tagsmith",
        accepts: { folders: true, extensions: [".mp3"] },
        actions: [],
        global_actions: [{ name: "sweep", label: "Sweep", confirm: "Sweep all?" }],
        settings_error: "Could not read settings.toml",
      };
    },
    async getStatus() {
      statusCalls += 1;
      if (failBusy) {
        const err = new Error("busy");
        err.kind = "busy";
        throw err;
      }
      if (releasePoll) {
        await new Promise((r) => {
          const done = releasePoll;
          releasePoll = null;
          done(r);
        });
      }
      return { running: null, waiting: [], history: [] };
    },
  });

  const app = createDockApp({}, doc, bridge, {
    scheduleFn() {
      return 1;
    },
    cancelFn() {},
  });
  await app.start();

  // Finding 5: settings_error surfaced in banner
  assert.equal(doc.getElementById("banner").hidden, false);
  assert.ok(
    doc.getElementById("banner-text").textContent.includes("Could not read settings.toml"),
  );
  doc.getElementById("banner-dismiss").click();
  assert.equal(doc.getElementById("banner").hidden, true);

  // Finding 2: pressing Escape (dialog cancel event) resolves confirm to false and cleans up
  doc.getElementById("global-actions").querySelector("button").click();
  await flush();
  const dialog = doc.getElementById("confirm-dialog");
  assert.equal(dialog.open, true);
  assert.equal(typeof dialog.oncancel, "function");
  let prevented = false;
  dialog.oncancel({
    preventDefault() {
      prevented = true;
    },
  });
  await flush();
  assert.equal(prevented, true);
  assert.equal(dialog.open, false);
  assert.equal(dialog.oncancel, null);
  assert.equal(bridge.calls.filter((c) => c[0] === "runGlobal").length, 0);

  // Finding 3a: overlapping refreshStatus calls are coalesced/skipped while in flight
  statusCalls = 0;
  let resumeFirst = null;
  releasePoll = (resolve) => {
    resumeFirst = resolve;
  };
  const p1 = app.refreshStatus();
  const p2 = app.refreshStatus();
  assert.equal(statusCalls, 1);
  resumeFirst();
  await Promise.all([p1, p2]);

  // Finding 3b: transient busy error on background poll does not flash alert banner
  failBusy = true;
  await app.refreshStatus();
  assert.equal(doc.getElementById("banner").hidden, true);

  app.stopPolling();
});
