import { createBridge } from "./bridge.js";
import { collectElements, requireEl } from "./elements.js";
import { initLibraryController } from "./library.js";
import { renderDoctorRows, renderReviewView } from "./render.js";
import {
  buildEditPayload,
  collectOptionalPaths,
  createReviewState,
  hasPendingEdits,
  parseCrf,
  parseTimestamp,
  stageManualCut,
  summarizeDoctorChecks,
} from "./review_model.js";
import {
  applyLoopbackControls,
  bindPathPickers,
  createStageRunners,
  extractWarnings,
  focusSettingField,
  isReviewPayload,
} from "./stages.js";

const els = collectElements();

/** @type {ReturnType<typeof createReviewState> | null} */
let reviewState = null;
/** @type {string | null} */
let lastClipsDir = null;
let isBusy = false;

/** @param {string} name @returns {string | null} */
function metaContent(name) {
  const el = document.querySelector(`meta[name="${name}"]`);
  return el ? el.getAttribute("content") : null;
}

const reviewToken = metaContent("camsplit-review-token");
const isLoopbackBrowser =
  Boolean(reviewToken) && !(/** @type {any} */ (window).webkit?.messageHandlers?.pageApp);

/** @param {{id: string, action: string, request: Record<string, any>}} message */
function postToHost(message) {
  const win = /** @type {any} */ (window);
  const handler = win.webkit?.messageHandlers?.pageApp;
  if (handler) {
    handler.postMessage(message);
    return;
  }
  if (!reviewToken) {
    throw new Error("PageAppLive host bridge is unavailable.");
  }
  void fetch("/api/action", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Review-Token": reviewToken },
    body: JSON.stringify(message),
  })
    .then(async (resp) => {
      /** @type {any} */
      let reply = null;
      try {
        reply = await resp.json();
      } catch {
        reply = null;
      }
      if (!resp.ok || !reply || reply.id !== message.id || !bridge.receive(reply)) {
        const detail =
          reply && reply.error && typeof reply.error.detail === "string"
            ? reply.error.detail
            : `HTTP ${resp.status}`;
        bridge.receive({ id: message.id, ok: false, error: { kind: "native", detail } });
      }
    })
    .catch((err) => {
      bridge.receive({ id: message.id, ok: false, error: { kind: "native", detail: String(err) } });
    });
}

const bridge = createBridge(postToHost, (msg) => {
  if (msg.event === "menu" && msg.item === "doctor") {
    void runDoctor();
  } else if (msg.event === "menu" && msg.item === "open") {
    void pickAndLoadRun();
  } else if (msg.event === "menu" && msg.item === "open-recent" && typeof msg.path === "string") {
    void loadRun(msg.path);
  } else if (msg.event === "recent-missing" && typeof msg.path === "string") {
    showBanner(
      `Recent folder moved or is unavailable: ${msg.path}. Use Open Run Folder to locate it.`,
      true,
    );
  }
});

/** @type {any} */ (window).pageApp = { receive: bridge.receive };

/** @param {string} text @param {boolean} [isError] */
function showBanner(text, isError = false) {
  if (els.bannerText) {
    els.bannerText.textContent = text;
  } else {
    els.banner.textContent = text;
  }
  els.banner.classList.toggle("error", isError);
  els.banner.classList.remove("hidden");
}

function clearBanner() {
  (els.bannerText || els.banner).textContent = "";
  els.banner.classList.remove("error");
  els.banner.classList.add("hidden");
}

/** @param {boolean} busy @param {boolean} [cancelable] */
function setBusy(busy, cancelable = false) {
  isBusy = busy;
  for (const btn of [
    els.openRunBtn, els.doctorBtn, els.setupModelsBtn, els.doctorFixBtn,
    els.doctorRecheckBtn, els.pickTapeBtn, els.cutBtn, els.cleanClipsBtn,
    els.categorizeClipsBtn, els.replanRunBtn, els.compareVideoBtn,
    els.compareAudioBtn, els.keepOutputsBtn, els.addCutBtn, els.manualCutInput,
    els.cleanModeSelect, els.categorizeToggle, els.crfInput, els.presetSelect,
    els.bitrateInput,
  ]) {
    if (btn) {
      btn.disabled = busy;
    }
  }
  els.applyEditsBtn.disabled = busy || !hasPendingEdits(reviewState);
  els.cancelBtn.classList.toggle("hidden", isLoopbackBrowser || !(busy && cancelable));
  renderReview();
  libraryCtrl?.syncBusy();
}

function renderReview() {
  if (reviewState) {
    renderReviewView(els, reviewState, isBusy, renderReview);
  }
}

/** @param {string} runDir */
async function loadRun(runDir) {
  if (isBusy) {
    return;
  }
  setBusy(true);
  showBanner("Loading run…");
  try {
    const reply = await bridge.call("load-run", { run_dir: runDir });
    if (reply.exit !== 0) {
      showBanner(reply.report || "Could not load run folder.", true);
      return;
    }
    reviewState = createReviewState(reply.result);
    lastClipsDir = null;
    els.revealBtn.classList.add("hidden");
    renderReview();
    showBanner(`Loaded ${reply.result.slug} (${reply.result.clips.length} clips).`);
  } catch (err) {
    showBanner(`Failed to load run: ${/** @type {Error} */ (err).message}`, true);
  } finally {
    setBusy(false);
  }
}

async function pickAndLoadRun() {
  if (isBusy) {
    return;
  }
  setBusy(true);
  try {
    const picked = await bridge.call("choose-folder", {});
    setBusy(false);
    if (picked && typeof picked.path === "string" && picked.path) {
      await loadRun(picked.path);
    }
  } catch (err) {
    setBusy(false);
    showBanner(`Could not choose folder: ${/** @type {Error} */ (err).message}`, true);
  }
}

/** @returns {Promise<{ ok: boolean, warnings: string[] }>} */
async function saveEdits() {
  if (!reviewState || !hasPendingEdits(reviewState)) {
    return { ok: true, warnings: [] };
  }
  showBanner("Saving plan.json atomically…");
  const reply = await bridge.call("update-plan", buildEditPayload(reviewState));
  if (reply.exit !== 0) {
    showBanner(reply.report || "Failed to update plan.", true);
    return { ok: false, warnings: [] };
  }
  const warnings = extractWarnings(reply);
  if (!isReviewPayload(reply.result)) {
    const detail = warnings.length > 0 ? warnings.join("; ") : "Review state reload failed.";
    showBanner(`Saved plan, but could not reload review state: ${detail}`, true);
    return { ok: false, warnings };
  }
  reviewState = createReviewState(reply.result);
  renderReview();
  const suffix = warnings.length > 0 ? ` Warning: ${warnings.join("; ")}` : "";
  showBanner(`Updated plan (${reply.result.clips.length} clips).${suffix}`, warnings.length > 0);
  return { ok: true, warnings };
}

async function runSaveEdits() {
  if (isBusy) {
    return;
  }
  setBusy(true);
  try {
    await saveEdits();
  } catch (err) {
    showBanner(`Failed to save plan edits: ${/** @type {Error} */ (err).message}`, true);
  } finally {
    setBusy(false);
  }
}

async function runCut() {
  if (!reviewState || isBusy) {
    return;
  }
  const tape = els.tapeInput.value.trim();
  if (!tape) {
    showBanner("Choose the source tape file before cutting.", true);
    return;
  }
  const crf = parseCrf(els.crfInput.value);
  if (crf === null) {
    showBanner("CRF must be a whole number from 0 to 51.", true);
    return;
  }
  setBusy(true, true);
  let warnSuffix = "";
  try {
    const saved = await saveEdits();
    if (!saved.ok) {
      return;
    }
    const hasWarnings = saved.warnings.length > 0;
    warnSuffix = hasWarnings ? ` Warning: ${saved.warnings.join("; ")}` : "";
    showBanner(`Cutting clips…${warnSuffix}`, hasWarnings);
    const cleanMode = els.cleanModeSelect ? els.cleanModeSelect.value : "video+audio";
    const doCategorize = Boolean(els.categorizeToggle && els.categorizeToggle.checked);
    const reply = await bridge.call("cut-plan", {
      run_dir: reviewState.runDir,
      tape,
      crf,
      preset: els.presetSelect.value,
      audio_bitrate: els.bitrateInput.value.trim(),
      ...collectOptionalPaths(els, !isLoopbackBrowser),
      clean_mode: cleanMode,
      ...(doCategorize ? { categorize: true } : {}),
    });
    const producedDir =
      reply.result && (reply.result.output_dir || reply.result.clips_dir)
        ? reply.result.output_dir || reply.result.clips_dir
        : null;
    if (producedDir) {
      lastClipsDir = producedDir;
      if (!isLoopbackBrowser) {
        els.revealBtn.classList.remove("hidden");
      }
    }
    const allWarnings = [...saved.warnings, ...extractWarnings(reply)];
    const anyWarn = allWarnings.length > 0;
    const finalWarn = anyWarn ? ` Warning: ${allWarnings.join("; ")}` : "";
    if (reply.exit !== 0) {
      showBanner(`${reply.report || "Cut failed."}${finalWarn}`, true);
      return;
    }
    showBanner(`Cut ${reply.result.clip_count} clips into ${lastClipsDir}.${finalWarn}`, anyWarn);
  } catch (err) {
    showBanner(
      `Cut stopped or failed: ${/** @type {Error} */ (err).message}${warnSuffix}`,
      true,
    );
  } finally {
    setBusy(false);
  }
}

/** @param {{ preserveBanner?: boolean }} [opts] */
async function runDoctor(opts = {}) {
  if (isBusy) {
    return;
  }
  els.doctorPanel.classList.remove("hidden");
  els.doctorList.replaceChildren();
  setBusy(true);
  if (!opts.preserveBanner) {
    showBanner("Running preflight diagnostics…");
  }
  try {
    const req = isLoopbackBrowser ? {} : collectOptionalPaths(els, true);
    const reply = await bridge.call("doctor", req);
    const checks = (reply.result && reply.result.checks) || [];
    const summary = summarizeDoctorChecks(checks);
    els.doctorFixBtn.classList.toggle("hidden", !summary.hasSetupModelsFix);
    renderDoctorRows(
      els.doctorList,
      checks,
      () => {
        void runSetupModels();
      },
      (key) => {
        focusSettingField(els, key);
      },
    );
    if (!opts.preserveBanner) {
      showBanner(
        `Preflight: ${summary.ok} ok, ${summary.warn} warnings, ${summary.fail} failures.`,
        summary.fail > 0,
      );
    }
  } catch (err) {
    if (!opts.preserveBanner) {
      showBanner(`Preflight failed: ${/** @type {Error} */ (err).message}`, true);
    }
  } finally {
    setBusy(false);
  }
}

async function runSetupModels() {
  if (isBusy) {
    return;
  }
  setBusy(true, true);
  showBanner("Setting up local models (downloading and verifying)…");
  let refreshDoctor = false;
  let preserveBanner = false;
  try {
    const req = isLoopbackBrowser ? {} : collectOptionalPaths(els, false);
    const reply = await bridge.call("setup-models", req);
    refreshDoctor = !els.doctorPanel.classList.contains("hidden");
    if (reply.exit !== 0) {
      preserveBanner = true;
      showBanner(reply.report || "Model setup had failures.", true);
    } else {
      showBanner(`Models ready: ${reply.result.ready} ready, ${reply.result.failed} failed.`);
    }
  } catch (err) {
    preserveBanner = true;
    showBanner(`Model setup stopped or failed: ${/** @type {Error} */ (err).message}`, true);
  } finally {
    setBusy(false);
  }
  if (refreshDoctor) {
    await runDoctor({ preserveBanner });
  }
}

const stages = createStageRunners({
  els,
  bridge,
  getState: () => reviewState,
  isBusy: () => isBusy,
  setBusy,
  showBanner,
  loadRun,
  isLoopback: isLoopbackBrowser,
  keepRetire: metaContent("camsplit-review-keep-retire") !== "false",
});

if (els.bannerDismissBtn) {
  els.bannerDismissBtn.addEventListener("click", clearBanner);
}
if (els.addCutBtn && els.manualCutInput) {
  const cutInput = els.manualCutInput;
  els.addCutBtn.addEventListener("click", () => {
    if (!reviewState) {
      return;
    }
    const val = parseTimestamp(cutInput.value);
    if (val === null) {
      showBanner("Enter cut time as seconds or HH:MM:SS.mmm.", true);
      return;
    }
    stageManualCut(reviewState, val);
    cutInput.value = "";
    renderReview();
  });
}
els.openRunBtn.addEventListener("click", () => void pickAndLoadRun());
els.pickTapeBtn.addEventListener("click", async () => {
  if (isBusy) {
    return;
  }
  setBusy(true);
  try {
    const action = isLoopbackBrowser ? "choose-tape" : "choose-file";
    const picked = await bridge.call(action, {});
    const path =
      picked && typeof picked.path === "string"
        ? picked.path
        : picked && picked.result && typeof picked.result.path === "string"
          ? picked.result.path
          : "";
    if (path) {
      els.tapeInput.value = path;
      showBanner(`Selected tape: ${path}`);
    } else if (picked && picked.exit && picked.exit !== 0 && picked.report) {
      showBanner(picked.report.trim(), true);
    }
  } catch (err) {
    showBanner(`Could not choose tape: ${/** @type {Error} */ (err).message}`, true);
  } finally {
    setBusy(false);
  }
});
els.applyEditsBtn.addEventListener("click", () => void runSaveEdits());
els.cutBtn.addEventListener("click", () => void runCut());
els.cleanClipsBtn?.addEventListener("click", () => void stages.runClean());
els.categorizeClipsBtn?.addEventListener("click", () => void stages.runCategorize());
els.replanRunBtn?.addEventListener("click", () => void stages.runReplan());
els.compareVideoBtn?.addEventListener("click", () => void stages.runCompare(false));
els.compareAudioBtn?.addEventListener("click", () => void stages.runCompare(true));
els.keepOutputsBtn?.addEventListener("click", () => void stages.runKeep());
els.cancelBtn.addEventListener("click", async () => {
  try {
    await bridge.call("cancel", {});
  } catch (err) {
    showBanner(`Cancel failed: ${/** @type {Error} */ (err).message}`, true);
  }
});
els.revealBtn.addEventListener("click", async () => {
  if (!lastClipsDir) {
    return;
  }
  try {
    await bridge.call("reveal", { path: lastClipsDir });
  } catch (err) {
    showBanner(`Could not reveal clips: ${/** @type {Error} */ (err).message}`, true);
  }
});
els.doctorBtn.addEventListener("click", () => void runDoctor());
els.doctorRecheckBtn.addEventListener("click", () => void runDoctor());
els.doctorFixBtn.addEventListener("click", () => void runSetupModels());
requireEl("btn-doctor-close").addEventListener("click", () => {
  els.doctorPanel.classList.add("hidden");
});
els.setupModelsBtn.addEventListener("click", () => void runSetupModels());
/** @type {ReturnType<typeof initLibraryController> | null} */
let libraryCtrl = null;
if (!isLoopbackBrowser) {
  bindPathPickers(els, bridge, showBanner, () => isBusy, setBusy);
} else if (reviewToken) {
  applyLoopbackControls(els, metaContent("camsplit-review-keep-dest"));
  els.closeReviewBtn.addEventListener("click", async () => {
    setBusy(true);
    try {
      const resp = await fetch("/api/close", {
        method: "POST",
        headers: { "X-Review-Token": reviewToken },
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      libraryCtrl?.stopPolling();
      showBanner("Review server stopped. You can close this tab.");
      els.closeReviewBtn.disabled = true;
    } catch (err) {
      showBanner(`Could not close review server: ${/** @type {Error} */ (err).message}`, true);
      setBusy(false);
    }
  });
}

const initialRun = metaContent("camsplit-review-run");
const initialTape = metaContent("camsplit-review-tape");
const initialLibrary = metaContent("camsplit-review-library");
const initialTab = metaContent("camsplit-review-tab");
const initialCleanMode = metaContent("camsplit-review-clean-mode");
if (initialTape) {
  els.tapeInput.value = initialTape;
}
if (
  initialCleanMode &&
  els.cleanModeSelect &&
  ["off", "video", "video+audio"].includes(initialCleanMode)
) {
  els.cleanModeSelect.value = initialCleanMode;
}
if (initialRun && initialTab !== "library") {
  void loadRun(initialRun);
}
libraryCtrl = initLibraryController({
  bridge,
  showBanner,
  reviewToken,
  isLoopback: isLoopbackBrowser,
  setBusy,
  isBusy: () => isBusy,
  initialLibrary,
  initialTab,
});
