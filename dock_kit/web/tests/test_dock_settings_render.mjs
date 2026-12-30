/**
 * Unit tests for dock_kit Settings view rendering, dirty-flag preservation, and section refreshes.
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

function makeBridge(overrides = {}) {
  return {
    onEvent() {
      return () => {};
    },
    postDroppedFiles() {
      return true;
    },
    async getManifestUi() {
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
    },
    async getStatus() {
      return { running: null, waiting: [], history: [] };
    },
    async chooseFolder() {
      return "C:\\Picked";
    },
    async chooseFile() {
      return "C:\\Picked\\file.txt";
    },
    async saveSettings(values) {
      return { values };
    },
    async saveTomlSwitches(values) {
      return { values };
    },
    async setNotifications(allowed) {
      return { allowed };
    },
    async secretStatus(id) {
      return { id, configured: false };
    },
    async openSecretSheet(id, opts) {
      return { id, configured: !opts?.clear };
    },
    ...overrides,
  };
}

const flush = () => new Promise((r) => setTimeout(r, 15));
const noPoll = { scheduleFn: () => 1, cancelFn() {} };

test("settings render: secret badge, refused notif toggle, and save re-render while focused", async () => {
  const doc = makeDom();
  const bridge = makeBridge({
    async setNotifications() {
      // Backend refuses turning notifications off and returns allowed: true
      return { allowed: true };
    },
    async saveSettings() {
      return { values: { library_path: "C:\\Canonical" } };
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");

  // Focus inside settingsViewEl
  const editBtn = settingsEl.querySelector(".btn-secret-edit");
  doc.activeElement = editBtn;

  // Secret edit must force re-render even while focus is inside settingsViewEl
  assert.equal(settingsEl.querySelector(".badge").textContent, "Not set");
  editBtn.click();
  await flush();
  assert.equal(settingsEl.querySelector(".badge").textContent, "Configured");

  // Refused notification toggle must not mark dirty and must re-render checkbox back to true
  const notifBox = settingsEl.querySelector(".notif-checkbox");
  doc.activeElement = notifBox;
  notifBox.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: notifBox });
  notifBox.dispatchEvent({ type: "change" });
  await flush();
  assert.equal(settingsEl.querySelector(".notif-checkbox").checked, true);

  // Successful saveSettings must force re-render with canonical values even while focused
  const textInput = settingsEl.querySelector(".field-input");
  doc.activeElement = textInput;
  textInput.value = "C:\\Edited";
  settingsEl.dispatchEvent({ type: "input", target: textInput });
  settingsEl.querySelector(".btn-save-settings").click();
  await flush();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\Canonical");

  app.stopPolling();
});

test("settings render: failed save keeps dirty flags true so background polls do not wipe edits", async () => {
  const doc = makeDom();
  const manifestObj = await makeBridge().getManifestUi();
  let failSave = true;
  const bridge = makeBridge({
    async getManifestUi() {
      return manifestObj;
    },
    async saveSettings(values) {
      if (failSave) {
        throw new Error("disk full");
      }
      return { values };
    },
    async saveTomlSwitches(values) {
      if (failSave) {
        throw new Error("toml locked");
      }
      return { values };
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  const textInput = settingsEl.querySelector(".field-input");
  textInput.value = "C:\\Unsaved";
  settingsEl.dispatchEvent({ type: "input", target: textInput });

  // Failed saveSettings must keep toolSettingsDirty = true
  settingsEl.querySelector(".btn-save-settings").click();
  await flush();
  assert.ok(doc.getElementById("banner-text").textContent.includes("disk full"));

  // Mutate a non-form manifest field so nextKey !== settingsKey during background poll
  doc.activeElement = null;
  manifestObj.notifications_allowed = !manifestObj.notifications_allowed;
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\Unsaved");

  // Save Tool Settings cleanly so toolSettingsDirty becomes false before testing TOML failure alone
  failSave = false;
  settingsEl.querySelector(".btn-save-settings").click();
  await flush();
  assert.equal(manifestObj.settings_values.library_path, "C:\\Unsaved");
  doc.activeElement = null;
  manifestObj.settings_values = { library_path: "C:\\FromPoll" };
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\FromPoll");

  // Failed saveTomlSwitches must keep tomlSwitchesDirty = true as the sole dirty flag
  failSave = true;
  const tomlBox = settingsEl.querySelector(".toml-switch-checkbox");
  tomlBox.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: tomlBox });
  settingsEl.querySelector(".btn-save-toml").click();
  await flush();
  assert.ok(doc.getElementById("banner-text").textContent.includes("toml locked"));

  doc.activeElement = null;
  manifestObj.notifications_allowed = !manifestObj.notifications_allowed;
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, false);

  // Once saveTomlSwitches succeeds, TOML switches re-render cleanly
  failSave = false;
  settingsEl.querySelector(".btn-save-toml").click();
  await flush();
  assert.equal(manifestObj.toml_switch_values.flag_a, false);
  doc.activeElement = null;
  manifestObj.toml_switch_values = { flag_a: true };
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, true);

  app.stopPolling();
});

test("settings render: handleBrowsePath marks Tool Settings dirty against background polls", async () => {
  const doc = makeDom();
  const manifestObj = {
    display_name: "DockTest",
    accepts: { folders: true, extensions: [".mp3"] },
    actions: [],
    global_actions: [],
    settings: [{ key: "library_path", label: "Library", group: "General", kind: "folder" }],
    settings_values: { library_path: "C:\\Initial" },
    collapsed_groups: [],
    secrets: [],
    toml_switches: [],
    toml_switch_values: {},
    notifications_allowed: true,
  };
  const bridge = makeBridge({
    async getManifestUi() {
      return manifestObj;
    },
    async chooseFolder() {
      return "C:\\BrowsedDir";
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");
  settingsEl.querySelector(".btn-browse").click();
  await flush();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\BrowsedDir");

  // Simulate external manifest drift + background poll with focus outside settings
  doc.activeElement = null;
  manifestObj.notifications_allowed = false;
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\BrowsedDir");

  app.stopPolling();
});

test("settings render: notification toggle and secret sheet preserve unsaved edits and do not stick dirty", async () => {
  const doc = makeDom();
  const manifestObj = {
    display_name: "DockTest",
    accepts: { folders: true, extensions: [".mp3"] },
    actions: [],
    global_actions: [],
    settings: [{ key: "library_path", label: "Library", group: "General", kind: "text" }],
    settings_values: { library_path: "C:\\Initial" },
    collapsed_groups: [],
    secrets: [{ id: "api_key", label: "API Key" }],
    toml_switches: [{ id: "flag_a", label: "Flag A", default: true }],
    toml_switch_values: { flag_a: true },
    notifications_allowed: true,
  };
  const bridge = makeBridge({
    async getManifestUi() {
      return manifestObj;
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");

  // First verify clean toggle + secret sheet does NOT leave dirty stuck
  const notifBoxClean = settingsEl.querySelector(".notif-checkbox");
  notifBoxClean.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: notifBoxClean });
  notifBoxClean.dispatchEvent({ type: "change" });
  await flush();
  settingsEl.querySelector(".btn-secret-edit").click();
  await flush();
  assert.equal(settingsEl.querySelector(".badge").textContent, "Configured");
  assert.equal(settingsEl.querySelector(".notif-checkbox").checked, false);

  doc.activeElement = null;
  manifestObj.settings_values = { library_path: "C:\\FromPoll" };
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\FromPoll");

  // Now make unsaved edits in BOTH Tool Settings and TOML Switches
  const textInput = settingsEl.querySelector(".field-input");
  textInput.value = "C:\\UnsavedTool";
  settingsEl.dispatchEvent({ type: "input", target: textInput });
  const tomlBox = settingsEl.querySelector(".toml-switch-checkbox");
  tomlBox.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: tomlBox });

  // Toggle notifications back on -> must preserve both unsaved sections
  const notifBox = settingsEl.querySelector(".notif-checkbox");
  notifBox.checked = true;
  settingsEl.dispatchEvent({ type: "change", target: notifBox });
  notifBox.dispatchEvent({ type: "change" });
  await flush();
  assert.equal(settingsEl.querySelector(".notif-checkbox").checked, true);
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\UnsavedTool");
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, false);

  // Clear secret -> must update secret badge and preserve both unsaved sections
  settingsEl.querySelector(".btn-secret-clear").click();
  await flush();
  assert.equal(settingsEl.querySelector(".badge").textContent, "Not set");
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\UnsavedTool");
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, false);

  app.stopPolling();
});

test("settings render: saving Tool Settings preserves unsaved TOML edits and vice versa", async () => {
  const doc = makeDom();
  const manifestObj = {
    display_name: "DockTest",
    accepts: { folders: true, extensions: [".mp3"] },
    actions: [],
    global_actions: [],
    settings: [{ key: "library_path", label: "Library", group: "General", kind: "text" }],
    settings_values: { library_path: "C:\\Initial" },
    collapsed_groups: [],
    secrets: [],
    toml_switches: [{ id: "flag_a", label: "Flag A", default: true }],
    toml_switch_values: { flag_a: true },
    notifications_allowed: true,
  };
  const bridge = makeBridge({
    async getManifestUi() {
      return manifestObj;
    },
    async saveSettings() {
      return { values: { library_path: "C:\\CanonicalTool" } };
    },
    async saveTomlSwitches(values) {
      return { values };
    },
  });
  const app = createDockApp({}, doc, bridge, noPoll);
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");

  // Edit both sections
  const textInput = settingsEl.querySelector(".field-input");
  textInput.value = "C:\\DraftTool";
  settingsEl.dispatchEvent({ type: "input", target: textInput });
  const tomlBox = settingsEl.querySelector(".toml-switch-checkbox");
  tomlBox.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: tomlBox });

  // Save Tool Settings -> canonical Tool Settings rendered, unsaved TOML preserved
  settingsEl.querySelector(".btn-save-settings").click();
  await flush();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\CanonicalTool");
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, false);

  // Background poll must not wipe unsaved TOML edit
  doc.activeElement = null;
  manifestObj.notifications_allowed = false;
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, false);

  // Edit Tool Settings again, then save TOML Switches -> unsaved Tool Settings preserved
  const textInput2 = settingsEl.querySelector(".field-input");
  textInput2.value = "C:\\DraftTool2";
  settingsEl.dispatchEvent({ type: "input", target: textInput2 });
  settingsEl.querySelector(".btn-save-toml").click();
  await flush();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\DraftTool2");
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, false);

  // Background poll must not wipe unsaved Tool Settings edit
  manifestObj.notifications_allowed = true;
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\DraftTool2");

  // Saving Tool Settings clears the last dirty flag so future polls can re-render
  settingsEl.querySelector(".btn-save-settings").click();
  await flush();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\CanonicalTool");
  manifestObj.settings_values = { library_path: "C:\\AfterClean" };
  await app.refreshStatus();
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\AfterClean");

  app.stopPolling();
});

test("settings render: failed setNotifications reverts checkbox while preserving unsaved edits", async () => {
  const doc = makeDom();
  const bridge = makeBridge({
    async setNotifications() {
      throw new Error("notification permission denied");
    },
  });
  const app = createDockApp({}, doc, bridge, { scheduleFn: () => 1, cancelFn() {} });
  await app.start();

  doc.getElementById("btn-settings").click();
  const settingsEl = doc.getElementById("settings-view");

  // Make unsaved edits in Tool Settings and TOML Switches
  const textInput = settingsEl.querySelector(".field-input");
  textInput.value = "C:\\UnsavedTool";
  settingsEl.dispatchEvent({ type: "input", target: textInput });
  const tomlBox = settingsEl.querySelector(".toml-switch-checkbox");
  tomlBox.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: tomlBox });

  // Toggle notifications off; bridge throws -> checkbox must revert to true, unsaved edits stay
  const notifBox = settingsEl.querySelector(".notif-checkbox");
  notifBox.checked = false;
  settingsEl.dispatchEvent({ type: "change", target: notifBox });
  notifBox.dispatchEvent({ type: "change" });
  await flush();

  assert.ok(doc.getElementById("banner-text").textContent.includes("notification permission denied"));
  assert.equal(settingsEl.querySelector(".notif-checkbox").checked, true);
  assert.equal(settingsEl.querySelector(".field-input").value, "C:\\UnsavedTool");
  assert.equal(settingsEl.querySelector(".toml-switch-checkbox").checked, false);

  app.stopPolling();
});
