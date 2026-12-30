import test from "node:test";
import assert from "node:assert/strict";

import { renderRunList } from "../js/run_list.js";
import { renderRunPane } from "../js/run_pane.js";
import { renderSettingsView } from "../js/settings_view.js";
import { createFakeDocument } from "./fake_dom.mjs";

test("views: run_list, run_pane, and settings_view cover all branches", () => {
  const doc = createFakeDocument();
  const listEl = doc.createElement("aside");
  const hits = [];
  renderRunList(
    listEl,
    {
      accepts: { folders: true, extensions: [".mp3"] },
      running: { job_id: "r1", item: "C:\\a", action: "run" },
      waiting: [{ job_id: "w1", item: "C:\\b" }],
      history: [{ job_id: "h1", item: "C:\\c", exit_code: 0, summary: "ok" }],
      selectedJobId: "r1",
      coverSpec: { row_thumbnail: true },
      rowThumbnails: { h1: "data:image/png;base64,AA" },
    },
    {
      onDropFiles: (f) => hits.push(["drop", f.length]),
      onChooseFiles: () => hits.push(["files"]),
      onChooseFolder: () => hits.push(["folder"]),
      onStop: (id) => hits.push(["stop", id]),
      onRemove: (id) => hits.push(["remove", id]),
      onSelect: (id) => hits.push(["select", id]),
      onForget: (id) => hits.push(["forget", id]),
      onClearHistory: () => hits.push(["clear"]),
    },
    doc,
  );
  const dz = listEl.querySelector(".dropzone");
  dz.dispatchEvent({ type: "dragover" });
  dz.dispatchEvent({ type: "dragleave" });
  dz.dispatchEvent({ type: "drop", dataTransfer: { files: ["f1"] } });
  dz.dispatchEvent({ type: "drop", dataTransfer: { files: [] } });
  listEl.querySelector(".btn-add-files").click();
  listEl.querySelector(".btn-add-folder").click();
  listEl.querySelector(".running-title-btn").click();
  listEl.querySelector(".btn-stop").click();
  listEl.querySelector(".pending-row .job-row-main").click();
  listEl.querySelector(".btn-remove").click();
  listEl.querySelector(".history-row .job-row-main").click();
  listEl.querySelector(".btn-forget").click();
  listEl.querySelector(".btn-clear-history").click();
  assert.ok(hits.length >= 9);

  renderRunList(
    listEl,
    {
      accepts: { folders: true, extensions: [] },
      running: { job_id: "r1", item: "C:\\a", progress_values: { done: 1, total: 2 } },
      waiting: [{ job_id: "w1", item: "C:\\b", action: "run" }],
      history: [],
      selectedJobId: "w1",
    },
    {
      onDropFiles() {},
      onChooseFiles() {},
      onChooseFolder() {},
      onStop() {},
      onRemove() {},
      onSelect() {},
      onForget() {},
      onClearHistory() {},
    },
    doc,
  );
  assert.ok(listEl.textContent.includes("No completed jobs yet."));
  renderRunList(
    listEl,
    { accepts: null, history: [{ job_id: "h2", item: "C:\\d", exit_code: 0 }], selectedJobId: "h2" },
    {
      onDropFiles() {},
      onChooseFiles() {},
      onChooseFolder() {},
      onStop() {},
      onRemove() {},
      onSelect() {},
      onForget() {},
      onClearHistory() {},
    },
    doc,
  );
  renderRunList(listEl, {}, {}, doc);
  assert.ok(listEl.textContent.includes("No completed jobs yet."));

  const paneEl = doc.createElement("section");
  renderRunPane(paneEl, { job: null }, {}, doc);
  assert.ok(paneEl.textContent.includes("No job selected"));

  const paneHits = [];
  renderRunPane(
    paneEl,
    {
      job: {
        job_id: "h1",
        item: "C:\\Music\\Album",
        action: "run",
        exit_code: 0,
        summary: "Summary",
        started: "2026-12-29T10:00:00Z",
        ended: "2026-12-29T10:02:05Z",
        values: { shrink: "1" },
      },
      manifest: {
        actions: [
          {
            name: "run",
            label: "Fix",
            again_label: "Fix again",
            offered_on: ["run"],
            callouts: [{ field: "shrink", tone: "info", action: "shrink", text: "Shrink" }],
            media: { before: "b", after: "a", unchanged_label: "Same" },
            tracks: {
              list: "tracks",
              name: "path",
              outcome: "status",
              details: [["Tag", "tag"]],
              outcomes: { ok: "done" },
              notes: { ok: "Track note" },
              run_notes: "rn",
              run_errors: "re",
            },
          },
          { name: "shrink", label: "Shrink", offered_on: ["run"], offer_when: { field: "shrink", above: 0 } },
        ],
        app: { cover: { show_squareness: true } },
      },
      selectedRecord: { rn: ["N1"], re: ["E1"], tracks: [{ path: "01.mp3", status: "ok", tag: "v2" }] },
      coverPreview: { data_url: "data:image/png;base64,AA", width: 400, height: 300, square: false },
      picturePreviews: [
        { label: "Crop", action: "shrink", data_url: "data:image/png;base64,BB" },
        { data_url: "data:image/png;base64,CC" },
      ],
      mediaPreviews: { before: { data_url: "data:image/png;base64,AA" }, after: { data_url: "data:image/png;base64,AA" } },
    },
    { onReveal: (p) => paneHits.push(["reveal", p]), onRunAction: (a) => paneHits.push(["act", a.name]) },
    doc,
  );
  paneEl.querySelector(".btn-reveal").click();
  paneEl.querySelector(".callout-item button").click();
  paneEl.querySelector(".picture-card button").click();
  paneEl.querySelector(".btn-action").click();
  assert.ok(paneEl.textContent.includes("Not square"));
  assert.ok(paneEl.textContent.includes("Same"));
  const unchangedImg = paneEl.querySelector(".media-section img");
  assert.ok(unchangedImg);
  assert.equal(unchangedImg.src, "data:image/png;base64,AA");
  assert.equal(unchangedImg.alt, "Same");
  assert.ok(paneEl.textContent.includes("2m 5s"));

  renderRunPane(
    paneEl,
    {
      job: {
        job_id: "g1",
        item: "",
        exit_code: 0,
        started: "2026-12-29T10:00:00Z",
        ended: "2026-12-29T10:00:10Z",
        values: { warn: "1" },
      },
      manifest: {
        actions: [
          {
            name: "run",
            label: "Run",
            callouts: [{ field: "warn", tone: "info", text: "Note without button" }],
          },
        ],
        app: {
          cover: { show_squareness: false },
          tracks: { list: "tracks", name: "p", outcome: "o" },
          media: { before_label: "Old", after_label: "New" },
        },
      },
      selectedRecord: { tracks: [{ p: "a.mp3", o: "done" }] },
      coverPreview: { data_url: "data:image/png;base64,AA" },
      mediaPreviews: {
        before: { data_url: "data:image/png;base64,AA" },
        after: { data_url: "data:image/png;base64,BB", width: 10, height: 10 },
      },
    },
    {},
    doc,
  );
  assert.ok(paneEl.textContent.includes("10s"));
  renderRunPane(
    paneEl,
    {
      job: { job_id: "g2", item: "", exit_code: 0, started: "bad", ended: "bad" },
      manifest: {},
      mediaPreviews: { before: null, after: { data_url: "data:image/png;base64,AA" } },
    },
    {},
    doc,
  );
  assert.ok(paneEl.textContent.includes("None"));

  const settingsEl = doc.createElement("section");
  const sHits = [];
  renderSettingsView(
    settingsEl,
    {
      settings: [
        { key: "flag", label: "Flag", group: "G1", kind: "switch" },
        { key: "mode", label: "Mode", group: "G1", kind: "choice", choices: ["fast"], default_hint: "fast" },
        { key: "mode2", label: "Mode2", group: "G1", kind: "choice" },
        { key: "num", label: "Num", group: "G1", kind: "number", min: 1, max: 10, integer: true, default_hint: "5" },
        { key: "num2", label: "Num2", group: "G1", kind: "number" },
        { key: "txt", label: "Txt", group: "G1", kind: "text", pattern: "^[a-z]+$" },
        { key: "dir", label: "Dir", group: "G1", kind: "folder" },
      ],
      settingsValues: { flag: true, mode: "fast", num: 2, txt: "abc", dir: "C:\\x" },
      collapsedGroups: [],
      secrets: [
        { id: "s1", label: "Sec1", help: "Help1" },
        { id: "s2", label: "Sec2" },
      ],
      secretStatuses: { s1: { configured: true } },
      tomlSwitches: [
        { id: "t1", label: "T1", help: "TH", default: true },
        { id: "t2", label: "T2", default: false },
      ],
      tomlSwitchValues: { t1: false },
      notificationsAllowed: true,
    },
    {
      onSaveSettings: (v) => sHits.push(["save", v]),
      onBrowsePath: (sp) => sHits.push(["browse", sp.key]),
      onEditSecret: (s) => sHits.push(["edit", s.id]),
      onClearSecret: (s) => sHits.push(["clear", s.id]),
      onSaveTomlSwitches: (v) => sHits.push(["toml", v]),
      onToggleNotifications: (b) => sHits.push(["notif", b]),
      onClose: () => sHits.push(["close"]),
    },
    doc,
  );
  settingsEl.querySelector(".btn-close-settings").click();
  settingsEl.querySelector(".notif-checkbox").dispatchEvent({ type: "change" });
  settingsEl.querySelector(".btn-browse").click();
  settingsEl.querySelector(".btn-save-settings").click();
  settingsEl.querySelector("#setting-txt").value = "123";
  settingsEl.querySelector(".btn-save-settings").click();
  settingsEl.querySelector("#setting-txt").value = "";
  settingsEl.querySelector("#setting-num").value = "";
  settingsEl.querySelector("#setting-mode").value = "";
  settingsEl.querySelector("#setting-flag").checked = false;
  settingsEl.querySelector(".btn-save-settings").click();
  settingsEl.querySelector(".btn-secret-edit").click();
  settingsEl.querySelector(".btn-secret-clear").click();
  settingsEl.querySelector(".btn-save-toml").click();
  assert.ok(sHits.length >= 8);

  renderSettingsView(
    settingsEl,
    { settings: [], secrets: [], tomlSwitches: [], notificationsAllowed: false },
    { onClose() {}, onToggleNotifications() {} },
    doc,
  );
  renderSettingsView(
    settingsEl,
    {
      settings: [{ key: "k", label: "K", group: "G", kind: "text" }],
      tomlSwitches: [{ id: "t", label: "T", default: true }],
    },
    { onClose() {}, onToggleNotifications() {}, onSaveSettings() {}, onSaveTomlSwitches() {} },
    doc,
  );
});
