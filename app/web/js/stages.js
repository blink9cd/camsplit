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
 * Extract non-empty warning strings from a backend reply envelope.
 * @param {any} reply
 * @returns {string[]}
 */
export function extractWarnings(reply) {
  return reply && Array.isArray(reply.warnings)
    ? reply.warnings.filter((/** @type {unknown} */ w) => typeof w === "string" && w.length > 0)
    : [];
}

/**
 * True when *res* carries a complete review state payload (tape, clips, boundaries, rejected).
 * @param {any} res
 * @returns {boolean}
 */
export function isReviewPayload(res) {
  return Boolean(
    res &&
      typeof res === "object" &&
      res.tape &&
      Array.isArray(res.clips) &&
      Array.isArray(res.boundaries) &&
      Array.isArray(res.rejected),
  );
}

/**
 * Wire native file/folder picker buttons in PageAppLive mode.
 * @param {Record<string, any>} els
 * @param {ReturnType<typeof import("./bridge.js").createBridge>} bridge
 * @param {(text: string, isError?: boolean) => void} showBanner
 * @param {() => boolean} [isBusy]
 * @param {(busy: boolean) => void} [setBusy]
 */
export function bindPathPickers(els, bridge, showBanner, isBusy, setBusy) {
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
      if (isBusy && isBusy()) {
        return;
      }
      if (setBusy) {
        setBusy(true);
      }
      try {
        const picked = await bridge.call(action, {});
        if (picked && typeof picked.path === "string" && picked.path) {
          input.value = picked.path;
        }
      } catch (err) {
        showBanner(`Picker failed: ${/** @type {Error} */ (err).message}`, true);
      } finally {
        if (setBusy) {
          setBusy(false);
        }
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
 *   keepRetire?: boolean,
 *   confirmKeep?: (message: string) => boolean,
 * }} ctx
 */
export function createStageRunners(ctx) {
  const {
    els,
    bridge,
    getState,
    isBusy,
    setBusy,
    showBanner,
    loadRun,
    isLoopback,
    keepRetire = true,
    confirmKeep,
  } = ctx;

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
      const warnings = extractWarnings(reply);
      const warnSuffix = warnings.length > 0 ? ` Warning: ${warnings.join("; ")}` : "";
      const text = (reply.report || "").trim() || `${action} finished.`;
      showBanner(`${text}${warnSuffix}`, reply.exit !== 0 || warnings.length > 0);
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
      if (els.cleanModeSelect && els.cleanModeSelect.value === "off") {
        showBanner("Clean is set to off; choose Video or Video + Audio first.", true);
        return Promise.resolve(null);
      }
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
      const confirmFn =
        confirmKeep ||
        (typeof window !== "undefined" && typeof window.confirm === "function"
          ? (msg) => window.confirm(msg)
          : () => true);
      const prompt = keepRetire
        ? `Copy outputs to ${dest} and mark this work area as retired?`
        : `Copy outputs to ${dest}?`;
      if (!confirmFn(prompt)) {
        return Promise.resolve(null);
      }
      const tape = els.tapeInput ? els.tapeInput.value.trim() : "";
      return invokeStage(
        "keep-outputs",
        { dest, retire: keepRetire, ...(tape ? { tape } : {}) },
        false,
      );
    },
  };
}
