/**
 * Stage workflow handlers (clean, categorize, replan, compare, keep) and path pickers.
 */

import { collectOptionalPaths } from "./review_model.js";

/**
 * Expand Paths & Models and focus the field matching *key*.
 * @param {Record<string, any>} els
 * @param {string} key
 */
export function focusSettingField(els, key) {
  /** @type {Record<string, HTMLInputElement | undefined>} */
  const map = {
    work: els.optWork,
    whisper_model: els.optWhisper,
    vad_model: els.optVad,
    ollama_models: els.optOllama,
    caption_model: els.optCaption,
    keep_dest: els.optKeepDest,
  };
  if (els.pathsSection) {
    els.pathsSection.open = true;
  }
  const target = Object.hasOwn(map, key) ? map[key] : undefined;
  if (target && typeof target.focus === "function") {
    target.focus();
  }
}

/**
 * Configure controls specific to loopback browser review mode.
 * @param {Record<string, any>} els
 * @param {string | null} keepDest
 */
export function applyLoopbackControls(els, keepDest) {
  for (const btn of [els.openRunBtn, els.cancelBtn, els.revealBtn]) {
    btn.classList.add("hidden");
  }
  if (els.pathsSection) {
    els.pathsSection.classList.add("hidden");
  }
  if (keepDest && els.optKeepDest) {
    els.optKeepDest.value = keepDest;
  }
  if (els.keepOutputsBtn && (!els.optKeepDest || !els.optKeepDest.value.trim())) {
    els.keepOutputsBtn.classList.add("hidden");
  }
  els.tapeInput.readOnly = true;
  els.closeReviewBtn.classList.remove("hidden");
}

/**
 * Wire native file/folder picker buttons in PageAppLive mode.
 * @param {Record<string, any>} els
 * @param {ReturnType<typeof import("./bridge.js").createBridge>} bridge
 * @param {(text: string, isError?: boolean) => void} showBanner
 */
export function bindPathPickers(els, bridge, showBanner) {
  const bindings = [
    [els.pickWorkBtn, els.optWork, "choose-folder"],
    [els.pickWhisperBtn, els.optWhisper, "choose-file"],
    [els.pickVadBtn, els.optVad, "choose-file"],
    [els.pickOllamaBtn, els.optOllama, "choose-folder"],
    [els.pickKeepDestBtn, els.optKeepDest, "choose-folder"],
  ];
  for (const [btn, input, action] of bindings) {
    if (!btn || !input) {
      continue;
    }
    btn.addEventListener("click", async () => {
      try {
        const picked = await bridge.call(action, {});
        if (picked && typeof picked.path === "string" && picked.path) {
          input.value = picked.path;
        }
      } catch (err) {
        showBanner(`Picker failed: ${/** @type {Error} */ (err).message}`, true);
      }
    });
  }
}

/**
 * Create runners for clean, categorize, replan, compare, and keep actions.
 * @param {{
 *   els: Record<string, any>,
 *   bridge: ReturnType<typeof import("./bridge.js").createBridge>,
 *   getState: () => any,
 *   isBusy: () => boolean,
 *   setBusy: (busy: boolean, cancelable?: boolean) => void,
 *   showBanner: (text: string, isError?: boolean) => void,
 *   loadRun: (runDir: string) => Promise<void>,
 *   isLoopback: boolean,
 * }} ctx
 */
export function createStageRunners(ctx) {
  const { els, bridge, getState, isBusy, setBusy, showBanner, loadRun, isLoopback } = ctx;

  /** @param {string} action @param {Record<string, any>} extra @param {boolean} cancelable @param {boolean} [includeModels] */
  async function invokeStage(action, extra, cancelable, includeModels = false) {
    const state = getState();
    if (!state || isBusy()) {
      return null;
    }
    setBusy(true, cancelable);
    /** @type {any} */
    let reply = null;
    try {
      const optPaths = collectOptionalPaths(els, !isLoopback);
      /** @type {Record<string, any>} */
      const scopedPaths = includeModels
        ? optPaths
        : optPaths.work
          ? { work: optPaths.work }
          : {};
      const payload = {
        run_dir: state.runDir,
        ...scopedPaths,
        ...extra,
      };
      reply = await bridge.call(action, payload);
      const text = (reply.report || "").trim() || `${action} finished.`;
      showBanner(text, reply.exit !== 0);
    } catch (err) {
      showBanner(`${action} failed: ${/** @type {Error} */ (err).message}`, true);
      reply = null;
    } finally {
      setBusy(false);
    }
    return reply;
  }

  return {
    runClean: () => {
      const mode =
        els.cleanModeSelect && els.cleanModeSelect.value === "video"
          ? "video"
          : "video+audio";
      const tape = els.tapeInput.value.trim();
      return invokeStage("clean-clips", { clean_mode: mode, ...(tape ? { tape } : {}) }, true);
    },
    runCategorize: () => {
      const tape = els.tapeInput.value.trim();
      return invokeStage("categorize-clips", tape ? { tape } : {}, true, true);
    },
    runReplan: async () => {
      const reply = await invokeStage("replan-run", {}, false);
      if (reply && reply.exit === 0 && reply.result && reply.result.run_dir) {
        if (isLoopback) {
          const text = (reply.report || "").trim() || "replan-run finished.";
          showBanner(`${text} Re-open Review from the Dock app to inspect it.`);
        } else {
          await loadRun(reply.result.run_dir);
        }
      }
    },
    runCompare: (/** @type {boolean} */ audio) => {
      const tape = els.tapeInput.value.trim();
      return invokeStage("compare-clip", { audio, ...(tape ? { tape } : {}) }, true);
    },
    runKeep: () => {
      const dest = els.optKeepDest ? els.optKeepDest.value.trim() : "";
      if (!dest) {
        showBanner("Choose a Keep destination folder in Paths & Models first.", true);
        return Promise.resolve(null);
      }
      const tape = els.tapeInput ? els.tapeInput.value.trim() : "";
      return invokeStage("keep-outputs", { dest, retire: true, ...(tape ? { tape } : {}) }, false);
    },
  };
}
