/**
 * Unit tests for in-flight settings saves, browse-picker races, and per-section serialization.
 */

import test from "node:test";
import assert from "node:assert/strict";

import { createDockApp } from "../js/app.js";
import { createFakeDocument } from "./fake_dom.mjs";

function makeDom() {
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

function makeManifest() {
  return {
    display_name: "DockTest",
    accepts: { folders: true, extensions: [".mp3"] },
    actions: [],
    global_actions: [],
    settings: [
      { key: "library_path", label: "Library", group: "General", kind: "folder" },
    ],
    settings_values: { library_path: "C:\\Initial" },
    collapsed_groups: [],
    secrets: [{ id: "api_key", label: "API Key" }],
    toml_switches: [{ id: "flag_a", label: "Flag A", default: true }],
    toml_switch_values: { flag_a: true },
    notifications_allowed: true,
  };
}

function makeBridge(manifestObj, overrides = {}) {
  return {
    onEvent() { return () => {}; },
    postDroppedFiles() { return true; },
    async getManifestUi() { return manifestObj; },
    async getStatus() { return { running: null, waiting: [], history: [] }; },
    async chooseFolder() { return "C:\\Picked"; },
    async chooseFile() { return "C:\\Picked\\file.txt"; },
    async saveSettings(values) { return { values }; },
    async saveTomlSwitches(values) { return { values }; },
    async setNotifications(allowed) { return { allowed }; },
    async secretStatus(id) { return { id, configured: false }; },
    async openSecretSheet(id, opts) { return { id, configured: !opts?.clear }; },
    ...overrides,
  };
}

const flush = () => new Promise((r) => setTimeout(r, 15));
const noPoll = { scheduleFn: () => 1, cancelFn() {} };

test("settings inflight: edit during saveSettings is preserved as sole dirty flag", async () => {
  const doc = makeDom();
  const manifestObj = makeManifest();
  let resolveToolSave;
  const bridge = makeBridge(manifestObj, {
    saveSettings() {
      return new Promise((resolve) => { resolveToolSave = resolve; });
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");

  const textInput = settingsEl.querySelector(".field-input");
  textInput.value = "C:\\FirstEdit";
  settingsEl.dispatchEvent({ type: "input", target: textInput });
  settingsEl.querySelector(".btn-save-settings").click();
  textInput.value = "C:\\InFlightEdit";
  settingsEl.dispatchEvent({ type: "input", target: textInput });

  resolveToolSave({ values: { library_path: "C:\\FirstEdit" } });
  await flush();
  assert.equal(manifestObj.settings_values.library_path, "C:\\FirstEdit");
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\InFlightEdit");

  doc.activeElement = null;
  manifestObj.notifications_allowed = false;
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\InFlightEdit");

  app.stopPolling();
});

test("settings inflight: edit during saveTomlSwitches is preserved as sole dirty flag", async () => {
  const doc = makeDom();
  const manifestObj = makeManifest();
  let resolveTomlSave;
  const bridge = makeBridge(manifestObj, {
    saveTomlSwitches() {
      return new Promise((resolve) => { resolveTomlSave = resolve; });
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");

  const tomlBox = settingsEl.querySelector(".toml-switch-checkbox");
  tomlBox.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: tomlBox });
  settingsEl.querySelector(".btn-save-toml").click();
  tomlBox.checked = true;
  settingsEl.dispatchEvent({ type: "change", target: tomlBox });

  resolveTomlSave({ values: { flag_a: false } });
  await flush();
  assert.equal(manifestObj.toml_switch_values.flag_a, false);
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, true);

  doc.activeElement = null;
  manifestObj.notifications_allowed = false;
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, true);

  app.stopPolling();
});

test("settings inflight: handleBrowsePath writes to live input after section re-renders", async () => {
  const doc = makeDom();
  const manifestObj = makeManifest();
  let resolveBrowse;
  const bridge = makeBridge(manifestObj, {
    chooseFolder() {
      return new Promise((resolve) => { resolveBrowse = resolve; });
    },
    async saveSettings() {
      return { values: { library_path: "C:\\SavedWhilePicking" } };
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  const originalInput = settingsEl.querySelector(".field-input");

  // Start folder picker, then saveSettings re-renders .tool-settings-section while picker is open
  settingsEl.querySelector(".btn-browse").click();
  settingsEl.querySelector(".btn-save-settings").click();
  await flush();

  const liveInput = settingsEl.querySelector(".field-input");
  assert.notEqual(liveInput, originalInput);
  assert.equal(liveInput.value, "C:\\SavedWhilePicking");

  // Resolving the picker must update the live input and mark Tool Settings dirty
  resolveBrowse("C:\\PickedAfterRerender");
  await flush();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\PickedAfterRerender");

  // Background poll must preserve the browsed value
  doc.activeElement = null;
  manifestObj.notifications_allowed = false;
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\PickedAfterRerender");

  app.stopPolling();
});

test("settings inflight: handleBrowsePath is a no-op if target input no longer exists", async () => {
  const doc = makeDom();
  const manifestObj = makeManifest();
  let resolveBrowse;
  const bridge = makeBridge(manifestObj, {
    chooseFolder() {
      return new Promise((resolve) => { resolveBrowse = resolve; });
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  settingsEl.querySelector(".btn-browse").click();

  // Remove the settings content before the picker resolves; must NOT mark dirty
  settingsEl.replaceChildren();
  resolveBrowse("C:\\OrphanedPick");
  await flush();

  // Background poll with manifest drift must re-render because toolSettingsDirty remained false
  doc.activeElement = null;
  manifestObj.settings_values = { library_path: "C:\\FromPoll" };
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\FromPoll");

  app.stopPolling();
});

test("settings inflight: handleBrowsePath ignores pick if Settings closed while picker was open", async () => {
  const doc = makeDom();
  const manifestObj = makeManifest();
  let resolveBrowse;
  const bridge = makeBridge(manifestObj, {
    chooseFolder() {
      return new Promise((resolve) => { resolveBrowse = resolve; });
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  settingsEl.querySelector(".btn-browse").click();

  // Close Settings before the native picker resolves
  doc.getElementById("btn-settings").click();
  assert.equal(settingsEl.hidden, true);

  resolveBrowse("C:\\PickedWhileClosed");
  await flush();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\Initial");

  // Reopen Settings; toolSettingsDirty must not be stuck true
  doc.getElementById("btn-settings").click();
  doc.activeElement = null;
  manifestObj.settings_values = { library_path: "C:\\FromPollAfterReopen" };
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\FromPollAfterReopen");

  app.stopPolling();
});

test("settings inflight: handleBrowsePath ignores stale pick after close and reopen", async () => {
  const doc = makeDom();
  const manifestObj = makeManifest();
  let resolveBrowse;
  const bridge = makeBridge(manifestObj, {
    chooseFolder() {
      return new Promise((resolve) => { resolveBrowse = resolve; });
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  settingsEl.querySelector(".btn-browse").click();

  // Close Settings and reopen before the native picker from the first session resolves
  doc.getElementById("btn-settings").click();
  assert.equal(settingsEl.hidden, true);
  doc.getElementById("btn-settings").click();
  assert.equal(settingsEl.hidden, false);

  resolveBrowse("C:\\StalePickFromPreviousSession");
  await flush();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\Initial");

  // toolSettingsDirty must not be stuck true; a subsequent poll must update the input
  doc.activeElement = null;
  manifestObj.settings_values = { library_path: "C:\\FromPollAfterStalePick" };
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\FromPollAfterStalePick");

  app.stopPolling();
});

test("settings inflight: concurrent saveSettings clicks are serialized per section", async () => {
  const doc = makeDom();
  const manifestObj = makeManifest();
  const resolvers = [];
  const calls = [];
  const bridge = makeBridge(manifestObj, {
    saveSettings(values) {
      calls.push({ ...values });
      return new Promise((resolve) => { resolvers.push(resolve); });
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  const textInput = settingsEl.querySelector(".field-input");

  textInput.value = "C:\\First";
  settingsEl.dispatchEvent({ type: "input", target: textInput });
  settingsEl.querySelector(".btn-save-settings").click();

  // Second save click while first is still in flight must be ignored
  textInput.value = "C:\\Second";
  settingsEl.dispatchEvent({ type: "input", target: textInput });
  settingsEl.querySelector(".btn-save-settings").click();
  assert.equal(calls.length, 1);

  // Settle first save; in-flight edit stays in input, and subsequent save is allowed again
  resolvers[0]({ values: { library_path: "C:\\First" } });
  await flush();
  assert.equal(manifestObj.settings_values.library_path, "C:\\First");
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\Second");

  settingsEl.querySelector(".btn-save-settings").click();
  assert.equal(calls.length, 2);
  resolvers[1]({ values: { library_path: "C:\\Second" } });
  await flush();
  assert.equal(manifestObj.settings_values.library_path, "C:\\Second");

  app.stopPolling();
});

test("settings inflight: concurrent saveTomlSwitches clicks are serialized per section", async () => {
  const doc = makeDom();
  const manifestObj = makeManifest();
  const resolvers = [];
  const calls = [];
  const bridge = makeBridge(manifestObj, {
    saveTomlSwitches(values) {
      calls.push({ ...values });
      return new Promise((resolve) => { resolvers.push(resolve); });
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  const tomlBox = settingsEl.querySelector(".toml-switch-checkbox");

  tomlBox.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: tomlBox });
  settingsEl.querySelector(".btn-save-toml").click();

  // Second save click while first is still in flight must be ignored
  tomlBox.checked = true;
  settingsEl.dispatchEvent({ type: "change", target: tomlBox });
  settingsEl.querySelector(".btn-save-toml").click();
  assert.equal(calls.length, 1);

  resolvers[0]({ values: { flag_a: false } });
  await flush();
  assert.equal(manifestObj.toml_switch_values.flag_a, false);
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, true);

  settingsEl.querySelector(".btn-save-toml").click();
  assert.equal(calls.length, 2);
  resolvers[1]({ values: { flag_a: true } });
  await flush();
  assert.equal(manifestObj.toml_switch_values.flag_a, true);

  app.stopPolling();
});
