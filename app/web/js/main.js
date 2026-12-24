import { createBridge } from "./bridge.js";
import { renderDoctorRows, renderReviewView } from "./render.js";
import {
  buildEditPayload,
  createReviewState,
  hasPendingEdits,
  parseCrf,
  summarizeDoctorChecks,
} from "./review_model.js";

/**
 * Require a DOM element by id.
 * @param {string} id
 * @returns {HTMLElement}
 */
function requireEl(id) {
  const el = document.getElementById(id);
  if (!el) {
    throw new Error(`Missing required element #${id}`);
  }
  return el;
}

const els = {
  summary: requireEl("run-summary"),
  banner: requireEl("status-banner"),
  doctorPanel: requireEl("doctor-panel"),
  doctorList: requireEl("doctor-list"),
  doctorFixBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-doctor-fix-models")),
  doctorRecheckBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-doctor-recheck")),
  openRunBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-open-run")),
  doctorBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-doctor")),
  setupModelsBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-setup-models")),
  cancelBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-cancel")),
  closeReviewBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-close-review")),
  pickTapeBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-pick-tape")),
  cutBar: requireEl("cut-bar"),
  clipsSection: requireEl("clips-section"),
  clipsBody: requireEl("clips-tbody"),
  boundariesSection: requireEl("boundaries-section"),
  boundariesList: requireEl("boundaries-list"),
  rejectedSection: requireEl("rejected-section"),
  rejectedList: requireEl("rejected-list"),
  applyEditsBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-apply-edits")),
  cutBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-cut")),
  revealBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-reveal-clips")),
  tapeInput: /** @type {HTMLInputElement} */ (requireEl("tape-path")),
  crfInput: /** @type {HTMLInputElement} */ (requireEl("crf-input")),
  presetSelect: /** @type {HTMLSelectElement} */ (requireEl("preset-select")),
  bitrateInput: /** @type {HTMLInputElement} */ (requireEl("bitrate-input")),
};

/** @type {ReturnType<typeof createReviewState> | null} */
let reviewState = null;
/** @type {string | null} */
let lastClipsDir = null;
let isBusy = false;

/**
 * Read a `<meta name="...">` content attribute if present.
 * @param {string} name
 * @returns {string | null}
 */
function metaContent(name) {
  const el = document.querySelector(`meta[name="${name}"]`);
  return el ? el.getAttribute("content") : null;
}

const reviewToken = metaContent("camsplit-review-token");

/**
 * Post one request message to the PageAppLive WKWebView handler or the Dock loopback server.
 * @param {{id: string, action: string, request: Record<string, any>}} message
 */
function postToHost(message) {
  const win = /** @type {any} */ (window);
  const handler = win.webkit && win.webkit.messageHandlers && win.webkit.messageHandlers.pageApp;
  if (handler) {
    handler.postMessage(message);
    return;
  }
  if (!reviewToken) {
    throw new Error("PageAppLive host bridge is unavailable.");
  }
  void fetch("/api/action", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Review-Token": reviewToken,
    },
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
      if (!resp.ok || !reply || !bridge.receive(reply)) {
        const detail =
          reply && reply.error && typeof reply.error.detail === "string"
            ? reply.error.detail
            : `HTTP ${resp.status}`;
        bridge.receive({
          id: message.id,
          ok: false,
          error: { kind: "native", detail },
        });
      }
    })
    .catch((err) => {
      bridge.receive({
        id: message.id,
        ok: false,
        error: { kind: "native", detail: String(err) },
      });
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
    showBanner(`Recent folder is no longer available: ${msg.path}`, true);
  }
});

/** @type {any} */ (window).pageApp = { receive: bridge.receive };

/**
 * Display a status or error message in the top banner.
 * @param {string} text
 * @param {boolean} [isError]
 */
function showBanner(text, isError = false) {
  els.banner.textContent = text;
  els.banner.classList.toggle("error", isError);
  els.banner.classList.remove("hidden");
}

/**
 * Toggle busy state across all action controls and show Cancel for cancelable runs.
 * @param {boolean} busy
 * @param {boolean} [cancelable]
 */
function setBusy(busy, cancelable = false) {
  isBusy = busy;
  for (const btn of [
    els.openRunBtn,
    els.doctorBtn,
    els.setupModelsBtn,
    els.doctorFixBtn,
    els.doctorRecheckBtn,
    els.pickTapeBtn,
    els.cutBtn,
  ]) {
    btn.disabled = busy;
  }
  els.applyEditsBtn.disabled = busy || !hasPendingEdits(reviewState);
  els.cancelBtn.classList.toggle("hidden", !(busy && cancelable));
}

function renderReview() {
  if (reviewState) {
    renderReviewView(els, reviewState, isBusy, renderReview);
  }
}

/**
 * Load one run folder via the backend.
 * @param {string} runDir
 */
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

/**
 * Save pending boundary edits atomically; returns true when clean/saved.
 * @returns {Promise<boolean>}
 */
async function saveEdits() {
  if (!reviewState || !hasPendingEdits(reviewState)) {
    return true;
  }
  showBanner("Saving plan.json atomically…");
  const reply = await bridge.call("update-plan", buildEditPayload(reviewState));
  if (reply.exit !== 0) {
    showBanner(reply.report || "Failed to update plan.", true);
    return false;
  }
  reviewState = createReviewState(reply.result);
  renderReview();
  showBanner(`Updated plan (${reply.result.clips.length} clips).`);
  return true;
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
  try {
    const saved = await saveEdits();
    if (!saved) {
      return;
    }
    showBanner("Cutting clips…");
    const reply = await bridge.call("cut-plan", {
      run_dir: reviewState.runDir,
      tape,
      crf,
      preset: els.presetSelect.value,
      audio_bitrate: els.bitrateInput.value.trim(),
    });
    if (reply.exit !== 0) {
      showBanner(reply.report || "Cut failed.", true);
      return;
    }
    lastClipsDir = reply.result.clips_dir;
    els.revealBtn.classList.remove("hidden");
    showBanner(`Cut ${reply.result.clip_count} clips into ${lastClipsDir}.`);
  } catch (err) {
    showBanner(`Cut stopped or failed: ${/** @type {Error} */ (err).message}`, true);
  } finally {
    setBusy(false);
  }
}

async function runDoctor() {
  if (isBusy) {
    return;
  }
  els.doctorPanel.classList.remove("hidden");
  els.doctorList.replaceChildren();
  setBusy(true);
  showBanner("Running preflight diagnostics…");
  try {
    const reply = await bridge.call("doctor", {});
    const checks = (reply.result && reply.result.checks) || [];
    const summary = summarizeDoctorChecks(checks);
    els.doctorFixBtn.classList.toggle("hidden", !summary.hasSetupModelsFix);
    renderDoctorRows(els.doctorList, checks, () => {
      void runSetupModels();
    });
    showBanner(
      `Preflight: ${summary.ok} ok, ${summary.warn} warnings, ${summary.fail} failures.`,
      summary.fail > 0,
    );
  } catch (err) {
    showBanner(`Preflight failed: ${/** @type {Error} */ (err).message}`, true);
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
  try {
    const reply = await bridge.call("setup-models", {});
    refreshDoctor = !els.doctorPanel.classList.contains("hidden");
    if (reply.exit !== 0) {
      showBanner(reply.report || "Model setup had failures.", true);
    } else {
      showBanner(
        `Models ready: ${reply.result.ready} ready, ${reply.result.failed} failed.`,
      );
    }
  } catch (err) {
    showBanner(`Model setup stopped or failed: ${/** @type {Error} */ (err).message}`, true);
  } finally {
    setBusy(false);
  }
  if (refreshDoctor) {
    await runDoctor();
  }
}

els.openRunBtn.addEventListener("click", () => {
  void pickAndLoadRun();
});
els.pickTapeBtn.addEventListener("click", async () => {
  if (isBusy) {
    return;
  }
  setBusy(true);
  try {
    const picked = await bridge.call("choose-file", {});
    if (picked && typeof picked.path === "string" && picked.path) {
      els.tapeInput.value = picked.path;
    }
  } catch (err) {
    showBanner(`Could not choose tape: ${/** @type {Error} */ (err).message}`, true);
  } finally {
    setBusy(false);
  }
});
els.applyEditsBtn.addEventListener("click", () => {
  void runSaveEdits();
});
els.cutBtn.addEventListener("click", () => {
  void runCut();
});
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
els.doctorBtn.addEventListener("click", () => {
  void runDoctor();
});
els.doctorRecheckBtn.addEventListener("click", () => {
  void runDoctor();
});
els.doctorFixBtn.addEventListener("click", () => {
  void runSetupModels();
});
requireEl("btn-doctor-close").addEventListener("click", () => {
  els.doctorPanel.classList.add("hidden");
});
els.setupModelsBtn.addEventListener("click", () => {
  void runSetupModels();
});

const isLoopbackBrowser =
  Boolean(reviewToken) &&
  !(
    /** @type {any} */ (window).webkit &&
    /** @type {any} */ (window).webkit.messageHandlers &&
    /** @type {any} */ (window).webkit.messageHandlers.pageApp
  );

if (isLoopbackBrowser && reviewToken) {
  for (const btn of [els.openRunBtn, els.pickTapeBtn, els.cancelBtn, els.revealBtn]) {
    btn.classList.add("hidden");
  }
  els.tapeInput.readOnly = true;
  els.closeReviewBtn.classList.remove("hidden");
  els.closeReviewBtn.addEventListener("click", async () => {
    setBusy(true);
    try {
      await fetch("/api/close", {
        method: "POST",
        headers: { "X-Review-Token": reviewToken },
      });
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
if (initialTape) {
  els.tapeInput.value = initialTape;
}
if (initialRun) {
  void loadRun(initialRun);
}
