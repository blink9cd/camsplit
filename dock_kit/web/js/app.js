/**
 * Application controller for the generic Dock Kit PageApp Web UI.
 *
 * Orchestrates manifest loading, adaptive polling, host events (`file-dropped`,
 * `drop-rejected`, `focus-job`, `menu`), confirm modals, native file/folder/secret
 * dialogs, and rendering across RunList, RunPane, and SettingsView.
 */

import { createDockBridge } from "./bridge.js";
import { renderRunList } from "./run_list.js";
import { renderRunPane } from "./run_pane.js";
import {
  buildSettingsModel, detectDirtySection, renderSettingsView, updateSettingsSection,
} from "./settings_view.js";
import {
  computePollIntervalMs, findJobById, formatTemplate,
  itemDirectory, itemDisplayName, selectInitialOrFocusedJob,
} from "./state.js";

/**
 * Create and wire a Dock UI application instance against `win`, `doc`, and `bridge`.
 * @param {any} win
 * @param {any} doc
 * @param {any} bridge
 */
export function createDockApp(
  win, doc, bridge, { scheduleFn = setTimeout, cancelFn = clearTimeout } = {},
) {
  /** @type {Record<string, any> | null} */
  let manifest = null;
  /** @type {Record<string, any> | null} */
  let status = null;
  /** @type {string | null} */
  let selectedJobId = null;
  /** @type {string | null} */
  let pendingFocusJobId = null;
  let settingsOpen = false;
  let settingsSession = 0;
  let toolSettingsDirty = false;
  let tomlSwitchesDirty = false;
  let toolEditSeq = 0;
  let tomlEditSeq = 0;
  let toolSaveInFlight = false;
  let tomlSaveInFlight = false;
  let settingsKey = "";
  /** @type {Record<string, any>} */
  let secretStatuses = {};
  /** @type {Record<string, string>} */
  const rowThumbnails = {};
  /** @type {ReturnType<typeof setTimeout> | null} */
  let pollTimer = null;
  let refreshInFlight = false;

  const titleEl = doc.getElementById("app-title");
  const globalBarEl = doc.getElementById("global-actions");
  const settingsBtnEl = doc.getElementById("btn-settings");
  const bannerEl = doc.getElementById("banner");
  const bannerTextEl = doc.getElementById("banner-text");
  const bannerDismissEl = doc.getElementById("banner-dismiss");
  const runListEl = doc.getElementById("run-list");
  const runPaneEl = doc.getElementById("run-pane");
  const settingsViewEl = doc.getElementById("settings-view");
  const confirmDialogEl = doc.getElementById("confirm-dialog");
  const confirmTextEl = doc.getElementById("confirm-text");
  const confirmOkEl = doc.getElementById("confirm-ok");
  const confirmCancelEl = doc.getElementById("confirm-cancel");

  /**
   * Show an error or notice banner.
   * @param {string} message
   * @param {"error" | "info"} [tone]
   */
  function showBanner(message, tone = "error") {
    bannerTextEl.textContent = message;
    bannerEl.classList.toggle("is-info", tone === "info");
    bannerEl.hidden = false;
  }

  function hideBanner() {
    bannerEl.hidden = true;
    bannerTextEl.textContent = "";
  }

  /**
   * Display the accessible `<dialog>` confirm modal and resolve to user choice.
   * @param {string} message
   * @returns {Promise<boolean>}
   */
  function askConfirm(message) {
    return new Promise((resolve) => {
      confirmTextEl.textContent = message;
      const finish = (accepted) => {
        confirmOkEl.onclick = null;
        confirmCancelEl.onclick = null;
        confirmDialogEl.oncancel = null;
        confirmDialogEl.close();
        resolve(accepted);
      };
      confirmOkEl.onclick = () => finish(true);
      confirmCancelEl.onclick = () => finish(false);
      confirmDialogEl.oncancel = (evt) => {
        evt.preventDefault();
        finish(false);
      };
      confirmDialogEl.showModal();
    });
  }

  function renderHeader() {
    const displayName = manifest?.display_name || "Dock";
    titleEl.textContent = String(displayName);
    doc.title = String(displayName);

    const globals = Array.isArray(manifest?.global_actions) ? manifest.global_actions : [];
    const buttons = globals.map((action) => {
      const btn = doc.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-small btn-global";
      btn.textContent = String(action.label || action.name);
      btn.addEventListener("click", () => void handleGlobalAction(action));
      return btn;
    });
    globalBarEl.replaceChildren(...buttons);
  }

  /** @param {boolean} open */
  function setSettingsOpen(open) {
    if (!open) { settingsSession += 1; }
    settingsOpen = open;
    renderAll();
  }

  const sHandlers = {
    onSaveSettings: (vals) => void handleSaveSettings(vals),
    onBrowsePath: (spec, input) => void handleBrowsePath(spec, input),
    onEditSecret: (sec) => void handleSecretSheet(sec, false),
    onClearSecret: (sec) => void handleSecretSheet(sec, true),
    onSaveTomlSwitches: (vals) => void handleSaveTomlSwitches(vals),
    onToggleNotifications: (ok) => void handleToggleNotifications(ok),
    onClose: () => setSettingsOpen(false),
  };

  /** @param {"notifications" | "tool" | "secrets" | "toml"} section */
  function refreshSettingsSection(section) {
    const sProps = buildSettingsModel(manifest, secretStatuses);
    updateSettingsSection(settingsViewEl, section, sProps, sHandlers, doc);
    if (settingsOpen) {
      settingsKey = JSON.stringify(sProps);
    }
  }

  function renderAll() {
    const waiting = Array.isArray(status?.waiting) ? status.waiting : [];
    const history = Array.isArray(status?.history) ? status.history : [];
    const runningId = status?.running?.job_id ?? null;
    const pendingIds = new Set(waiting.map((j) => j.job_id));

    if (selectedJobId && status?.cover_preview?.data_url) {
      rowThumbnails[selectedJobId] = status.cover_preview.data_url;
    }

    renderRunList(
      runListEl,
      {
        accepts: manifest?.accepts,
        chooseLabel: manifest?.app?.choose_label,
        running: status?.running ?? null,
        waiting,
        history,
        selectedJobId,
        coverSpec: manifest?.app?.cover,
        rowThumbnails,
      },
      {
        onDropFiles: (files) => bridge.postDroppedFiles(files),
        onChooseFiles: () => void handleChooseFiles(),
        onChooseFolder: () => void handleChooseFolder(),
        onStop: (id) => void mutateQueue(() => bridge.stop(id)),
        onRemove: (id) => void mutateQueue(() => bridge.remove(id)),
        onSelect: (id) => { selectedJobId = id; void refreshStatus(); },
        onForget: (id) => void mutateQueue(() => bridge.forget({ job_id: id })),
        onClearHistory: () => void mutateQueue(() => bridge.forget({ all: true })),
      },
      doc,
    );

    const selectedJob = findJobById(status, selectedJobId);
    renderRunPane(
      runPaneEl,
      {
        job: selectedJob,
        runningId,
        pendingIds,
        manifest,
        selectedRecord: status?.selected_record ?? null,
        coverPreview: status?.cover_preview ?? null,
        picturePreviews: status?.picture_previews ?? [],
        mediaPreviews: status?.media_previews ?? null,
      },
      {
        onReveal: (path) => void runSafe(() => bridge.reveal(path)),
        onRunAction: (action, job) => void handleItemAction(action, job),
      },
      doc,
    );

    settingsViewEl.hidden = !settingsOpen;
    if (!settingsOpen) {
      toolSettingsDirty = false;
      tomlSwitchesDirty = false;
      settingsKey = "";
    } else {
      const sProps = buildSettingsModel(manifest, secretStatuses);
      const nextKey = JSON.stringify(sProps);
      const focused = Boolean(doc.activeElement && settingsViewEl.contains(doc.activeElement));
      const anyDirty = toolSettingsDirty || tomlSwitchesDirty;
      if (!settingsKey || (!anyDirty && !focused && nextKey !== settingsKey)) {
        renderSettingsView(settingsViewEl, sProps, sHandlers, doc);
        settingsKey = nextKey;
      }
    }
  }

  /**
   * Run an async host action and surface any error in the alert banner.
   * @param {() => Promise<any>} fn
   * @param {boolean} [ignoreBusy]
   */
  async function runSafe(fn, ignoreBusy = false) {
    try {
      return await fn();
    } catch (err) {
      if (!(ignoreBusy && /** @type {any} */ (err)?.kind === "busy")) {
        showBanner(/** @type {Error} */ (err).message || String(err), "error");
      }
      return null;
    }
  }

  async function handleChooseFiles() {
    const picked = await runSafe(() =>
      bridge.chooseFile({
        extensions: manifest?.accepts?.extensions,
        title: manifest?.app?.choose_label || "Add Files",
        multiple: true,
      }),
    );
    if (Array.isArray(picked) && picked.length > 0) {
      await enqueuePaths(picked);
    }
  }

  async function handleChooseFolder() {
    const picked = await runSafe(() => bridge.chooseFolder({ title: "Add Folder" }));
    if (typeof picked === "string" && picked) {
      await enqueuePaths([picked]);
    }
  }

  /** @param {string[]} paths */
  async function enqueuePaths(paths) {
    const res = await runSafe(() => bridge.enqueue(paths));
    if (res) {
      if (Array.isArray(res.job_ids) && res.job_ids.length > 0) {
        selectedJobId = res.job_ids[0];
      }
      if (typeof res.refused === "number" && res.refused > 0) {
        showBanner(`Some items were refused (${res.refused}).`, "info");
      }
      await refreshStatus();
    }
  }

  /** @param {Record<string, any>} action */
  async function handleGlobalAction(action) {
    if (action.confirm) {
      const ok = await askConfirm(String(action.confirm));
      if (!ok) { return; }
    }
    const res = await runSafe(() => bridge.runGlobal(action.name));
    if (res?.job_id) {
      selectedJobId = res.job_id;
      await refreshStatus();
    }
  }

  /**
   * @param {Record<string, any>} action
   * @param {Record<string, any>} job
   */
  async function handleItemAction(action, job) {
    /** @type {string | null} */
    let extraFile = null;
    if (action.pick_file) {
      const pick = action.pick_file;
      const initialDir = pick.in_item ? itemDirectory(job.item) : undefined;
      const chosen = await runSafe(() =>
        bridge.chooseFile({
          extensions: pick.extensions,
          title: pick.prompt || action.label,
          initial_dir: initialDir,
        }),
      );
      if (typeof chosen !== "string" || !chosen) { return; }
      extraFile = chosen;
    }
    if (action.confirm) {
      const text = formatTemplate(action.confirm, {
        item_name: itemDisplayName(job.item),
        file_name: extraFile ? itemDisplayName(extraFile) : "",
      });
      const ok = await askConfirm(text);
      if (!ok) { return; }
    }
    const res = await runSafe(() =>
      bridge.enqueue([job.item], { action: action.name, extra_file: extraFile }),
    );
    if (res?.job_ids?.[0]) {
      selectedJobId = res.job_ids[0];
      await refreshStatus();
    }
  }

  /** @param {() => Promise<any>} fn */
  async function mutateQueue(fn) {
    if (await runSafe(fn)) {
      await refreshStatus();
    }
  }

  /** @param {Record<string, any>} values */
  async function handleSaveSettings(values) {
    if (toolSaveInFlight) { return; }
    toolSaveInFlight = true;
    try {
      const seq = toolEditSeq;
      const res = await runSafe(() => bridge.saveSettings(values));
      if (res && manifest) {
        manifest.settings_values = res.values ?? values;
        showBanner("Settings saved.", "info");
        if (seq === toolEditSeq) {
          toolSettingsDirty = false;
          refreshSettingsSection("tool");
        }
      }
    } finally { toolSaveInFlight = false; }
  }

  /**
   * @param {Record<string, any>} spec
   * @param {any} input
   */
  async function handleBrowsePath(spec, input) {
    const openSession = settingsSession;
    const picked = spec.kind === "folder"
      ? await runSafe(() => bridge.chooseFolder({ title: spec.label }))
      : await runSafe(() => bridge.chooseFile({ title: spec.label }));
    if (settingsOpen && openSession === settingsSession && typeof picked === "string" && picked) {
      const liveInput = settingsViewEl.contains(input)
        ? input
        : Array.from(settingsViewEl.querySelectorAll(".field-input")).find((el) => el.id === input.id);
      if (liveInput) {
        liveInput.value = picked;
        toolSettingsDirty = true;
        toolEditSeq += 1;
      }
    }
  }

  /**
   * @param {Record<string, any>} secret
   * @param {boolean} clear
   */
  async function handleSecretSheet(secret, clear) {
    const res = await runSafe(() => bridge.openSecretSheet(secret.id, clear ? { clear: true } : {}));
    if (res) {
      secretStatuses[secret.id] = res;
      refreshSettingsSection("secrets");
    }
  }

  /** @param {Record<string, boolean>} values */
  async function handleSaveTomlSwitches(values) {
    if (tomlSaveInFlight) { return; }
    tomlSaveInFlight = true;
    try {
      const seq = tomlEditSeq;
      const res = await runSafe(() => bridge.saveTomlSwitches(values));
      if (res && manifest) {
        manifest.toml_switch_values = res.values ?? values;
        showBanner("Configuration switches saved.", "info");
        if (seq === tomlEditSeq) {
          tomlSwitchesDirty = false;
          refreshSettingsSection("toml");
        }
      }
    } finally { tomlSaveInFlight = false; }
  }

  /** @param {boolean} allowed */
  async function handleToggleNotifications(allowed) {
    const res = await runSafe(() => bridge.setNotifications(allowed));
    if (manifest) {
      if (res) { manifest.notifications_allowed = Boolean(res.allowed); }
      refreshSettingsSection("notifications");
    }
  }

  async function refreshSecretStatuses() {
    const secrets = Array.isArray(manifest?.secrets) ? manifest.secrets : [];
    for (const sec of secrets) {
      const res = await runSafe(() => bridge.secretStatus(sec.id));
      if (res) {
        secretStatuses[sec.id] = res;
      }
    }
  }

  function scheduleNextPoll() {
    if (pollTimer !== null) { cancelFn(pollTimer); }
    pollTimer = scheduleFn(() => void refreshStatus(), computePollIntervalMs(status));
    const nodeTimer = /** @type {any} */ (pollTimer);
    if (nodeTimer && typeof nodeTimer.unref === "function") {
      nodeTimer.unref();
    }
  }

  async function refreshStatus() {
    if (refreshInFlight) { return; }
    refreshInFlight = true;
    try {
      const next = await runSafe(() => bridge.getStatus({ selected_job_id: selectedJobId }), true);
      if (next) {
        status = next;
        const nextSelected = selectInitialOrFocusedJob(status, selectedJobId, pendingFocusJobId);
        pendingFocusJobId = null;
        const selectionChanged = nextSelected !== selectedJobId;
        selectedJobId = nextSelected;
        if (selectionChanged && selectedJobId) {
          const detailed = await runSafe(() => bridge.getStatus({ selected_job_id: selectedJobId }), true);
          if (detailed) { status = detailed; }
        }
        renderAll();
      }
    } finally {
      refreshInFlight = false;
      scheduleNextPoll();
    }
  }

  function stopPolling() {
    if (pollTimer !== null) {
      cancelFn(pollTimer);
      pollTimer = null;
    }
  }

  const markSettingsDirty = (evt) => {
    const section = detectDirtySection(settingsViewEl, evt?.target);
    if (section === "tool") { toolSettingsDirty = true; toolEditSeq += 1; }
    else if (section === "toml") { tomlSwitchesDirty = true; tomlEditSeq += 1; }
  };
  settingsViewEl.addEventListener("input", markSettingsDirty);
  settingsViewEl.addEventListener("change", markSettingsDirty);
  settingsBtnEl.addEventListener("click", () => setSettingsOpen(!settingsOpen));
  bannerDismissEl.addEventListener("click", hideBanner);

  bridge.onEvent((evt) => {
    if (evt.event === "file-dropped" && Array.isArray(evt.paths)) { void enqueuePaths(evt.paths); }
    else if (evt.event === "drop-rejected") { showBanner(String(evt.reason || "Dropped items were rejected."), "error"); }
    else if (evt.event === "focus-job" && typeof evt.job_id === "string") { pendingFocusJobId = evt.job_id; void refreshStatus(); }
    else if (evt.event === "menu" && evt.item === "settings") { setSettingsOpen(true); }
  });

  if (typeof win.addEventListener === "function") {
    win.addEventListener("focus", () => void refreshStatus());
  }

  async function start() {
    manifest = await runSafe(() => bridge.getManifestUi());
    renderHeader();
    if (manifest?.settings_error) {
      showBanner(String(manifest.settings_error), "error");
    }
    await refreshSecretStatuses();
    await refreshStatus();
  }

  return { start, refreshStatus, stopPolling };
}

/* node:coverage disable */
// Browser auto-boot entry point; unit tests invoke createDockApp directly.
if (typeof window !== "undefined" && typeof document !== "undefined") {
  const dockBridge = createDockBridge(window);
  const app = createDockApp(window, document, dockBridge);
  void app.start();
}
/* node:coverage enable */
