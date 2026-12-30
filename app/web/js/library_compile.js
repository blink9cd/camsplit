/**
 * Compile Videos controller for Camsplit Review's Library / Re-date tab.
 *
 * Handles both synchronous cancelable native mode (`setBusy(true, true)`) and
 * non-blocking async loopback mode (`compile-library` -> `compile-status` polling +
 * `cancel-compile`), surfacing partial failures, OSError (`exit: 1`), and skip counts.
 */

import { optEl } from "./elements.js";
import { buildCompileRequest, formatCompileSummary } from "./library_model.js";

const DEFAULT_POLL_MS = 500;

/**
 * Collect optional DOM elements used by the Library / Re-date tab.
 */
export function collectLibraryElements() {
  return {
    cutTab: /** @type {HTMLButtonElement | null} */ (optEl("tab-cut-review")),
    libTab: /** @type {HTMLButtonElement | null} */ (optEl("tab-library")),
    cutView: optEl("cut-review-view"),
    libView: optEl("library-view"),
    dirInput: /** @type {HTMLInputElement | null} */ (optEl("lib-dir-input")),
    chooseBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-choose")),
    loadBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-load")),
    yearSel: /** @type {HTMLSelectElement | null} */ (optEl("lib-filter-year")),
    flagSel: /** @type {HTMLSelectElement | null} */ (optEl("lib-filter-flag")),
    searchInput: /** @type {HTMLInputElement | null} */ (optEl("lib-filter-search")),
    selectAll: /** @type {HTMLInputElement | null} */ (optEl("lib-select-all")),
    tbody: optEl("lib-clips-tbody"),
    videoEl: /** @type {HTMLVideoElement | null} */ (optEl("lib-video")),
    nativePreview: optEl("lib-native-preview"),
    revealClipBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-reveal-clip")),
    detailSummary: optEl("lib-detail-summary"),
    editDay: /** @type {HTMLInputElement | null} */ (optEl("lib-edit-day")),
    editTime: /** @type {HTMLInputElement | null} */ (optEl("lib-edit-time")),
    editUndated: /** @type {HTMLInputElement | null} */ (optEl("lib-edit-undated")),
    stageDateBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-stage-date")),
    shiftInput: /** @type {HTMLInputElement | null} */ (optEl("lib-shift-years")),
    stageShiftBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-stage-shift")),
    clearBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-clear-staged")),
    previewBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-preview")),
    applyBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-apply")),
    stagedCount: optEl("lib-staged-count"),
    previewList: optEl("lib-preview-list"),
  };
}

/**
 * Reset clip preview, editor inputs, selection header, and preview list.
 * @param {ReturnType<typeof collectLibraryElements>} dom
 */
export function resetLibraryEditorUI(dom) {
  if (dom.videoEl) {
    if (typeof dom.videoEl.pause === "function") {
      dom.videoEl.pause();
    }
    if (typeof dom.videoEl.removeAttribute === "function") {
      dom.videoEl.removeAttribute("src");
    }
  }
  if (dom.revealClipBtn) {
    dom.revealClipBtn.disabled = true;
  }
  if (dom.detailSummary) {
    dom.detailSummary.textContent = "Click a clip row to preview.";
  }
  if (dom.editDay) {
    dom.editDay.value = "";
  }
  if (dom.editTime) {
    dom.editTime.value = "";
  }
  if (dom.editUndated) {
    dom.editUndated.checked = false;
  }
  if (dom.shiftInput) {
    dom.shiftInput.value = "0";
  }
  if (dom.selectAll) {
    dom.selectAll.checked = false;
  }
  if (dom.previewList) {
    dom.previewList.replaceChildren();
  }
}

/**
 * Create the compile controls handler bound to the Library tab's state accessors.
 * @param {{
 *   bridge: { call: (action: string, req?: Record<string, any>) => Promise<any> },
 *   showBanner: (text: string, isError?: boolean) => void,
 *   isLoopback: boolean,
 *   getState: () => import("./library_model.js").LibraryState | null,
 *   isBusy: () => boolean,
 *   setBusy: (busy: boolean, cancelable?: boolean) => void,
 *   onBusyChange: () => void,
 *   pollMs?: number,
 * }} ctx
 */
export function createCompileController(ctx) {
  const {
    bridge,
    showBanner,
    isLoopback,
    getState,
    isBusy,
    setBusy,
    onBusyChange,
    pollMs = DEFAULT_POLL_MS,
  } = ctx;

  const compileDay = /** @type {HTMLInputElement | null} */ (optEl("lib-compile-day"));
  const compileMonth = /** @type {HTMLInputElement | null} */ (optEl("lib-compile-month"));
  const compileYear = /** @type {HTMLInputElement | null} */ (optEl("lib-compile-year"));
  const compileOverlay = /** @type {HTMLSelectElement | null} */ (optEl("lib-compile-overlay"));
  const compileChapters = /** @type {HTMLInputElement | null} */ (optEl("lib-compile-chapters"));
  const compileYearFilter = /** @type {HTMLSelectElement | null} */ (
    optEl("lib-compile-year-filter")
  );
  const compileBtn = /** @type {HTMLButtonElement | null} */ (optEl("btn-lib-compile"));
  const compileCancelBtn = /** @type {HTMLButtonElement | null} */ (
    optEl("btn-lib-compile-cancel")
  );
  const compileStatus = optEl("lib-compile-status");
  const compileErrors = optEl("lib-compile-errors");

  /** @param {Record<string, any>} reply */
  function renderCompileReply(reply) {
    const res = reply.result && typeof reply.result === "object" ? reply.result : {};
    const hasUnits = Array.isArray(res.units);
    if (reply.exit !== 0 && !hasUnits) {
      const msg = (reply.report || res.error || "Compilation failed.").trim();
      if (compileStatus) {
        compileStatus.textContent = msg;
      }
      showBanner(msg, true);
      return;
    }
    const summary = formatCompileSummary(res);
    if (compileStatus) {
      compileStatus.textContent = summary.text;
    }
    if (compileErrors) {
      compileErrors.replaceChildren();
      for (const errText of summary.errors) {
        const li = document.createElement("li");
        li.textContent = errText;
        compileErrors.appendChild(li);
      }
    }
    showBanner(`Compile complete: ${summary.text}`, reply.exit !== 0);
  }

  let pollingStopped = false;
  /** @type {ReturnType<typeof setTimeout> | null} */
  let pollTimer = null;
  /** @type {(() => void) | null} */
  let pollWake = null;

  function stopPolling() {
    pollingStopped = true;
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    if (pollWake) {
      const wake = pollWake;
      pollWake = null;
      wake();
    }
  }

  /** @returns {Promise<Record<string, any> | null>} */
  async function pollUntilDone() {
    let failures = 0;
    const maxFailures = 3;
    while (!pollingStopped) {
      const waitMs = pollMs * 2 ** failures;
      await new Promise((resolve) => {
        pollWake = () => {
          pollTimer = null;
          pollWake = null;
          resolve(undefined);
        };
        pollTimer = setTimeout(pollWake, waitMs);
      });
      if (pollingStopped) {
        return null;
      }
      /** @type {any} */
      let st;
      try {
        st = await bridge.call("compile-status", {});
        failures = 0;
      } catch (err) {
        failures += 1;
        if (failures >= maxFailures) {
          throw err;
        }
        continue;
      }
      if (pollingStopped) {
        return null;
      }
      const info = st && st.result ? st.result : {};
      if (!info.running) {
        return info.reply || st;
      }
    }
    return null;
  }

  async function runCompile() {
    const state = getState();
    if (!state || isBusy()) {
      return;
    }
    const built = buildCompileRequest(state, {
      day: Boolean(compileDay && compileDay.checked),
      month: Boolean(compileMonth && compileMonth.checked),
      year: Boolean(compileYear && compileYear.checked),
      overlay: compileOverlay ? compileOverlay.value : "date-card",
      chapters: compileChapters ? compileChapters.checked : true,
      yearFilter: compileYearFilter ? compileYearFilter.value : "",
    });
    if (!built.ok || !built.request) {
      showBanner(built.error || "Select at least one group.", true);
      return;
    }
    pollingStopped = false;
    setBusy(true, !isLoopback);
    onBusyChange();
    if (compileStatus) {
      compileStatus.textContent = "Compiling videos…";
    }
    if (compileErrors) {
      compileErrors.replaceChildren();
    }
    showBanner("Compiling videos…");
    try {
      let reply = await bridge.call("compile-library", built.request);
      if (reply.exit === 0 && reply.result && reply.result.async) {
        if (compileCancelBtn) {
          compileCancelBtn.classList.remove("hidden");
          compileCancelBtn.disabled = false;
        }
        const polled = await pollUntilDone();
        if (pollingStopped || !polled) {
          return;
        }
        reply = polled;
      }
      if (!pollingStopped) {
        renderCompileReply(reply);
      }
    } catch (err) {
      if (pollingStopped) {
        return;
      }
      const msg = `Compile failed: ${/** @type {Error} */ (err).message}`;
      if (compileStatus) {
        compileStatus.textContent = msg;
      }
      showBanner(msg, true);
    } finally {
      if (compileCancelBtn) {
        compileCancelBtn.classList.add("hidden");
        compileCancelBtn.disabled = false;
      }
      if (!pollingStopped) {
        setBusy(false);
        onBusyChange();
      }
    }
  }

  if (compileBtn) {
    compileBtn.addEventListener("click", () => void runCompile());
  }
  if (compileCancelBtn) {
    compileCancelBtn.addEventListener("click", async () => {
      compileCancelBtn.disabled = true;
      if (compileStatus) {
        compileStatus.textContent = "Canceling compilation…";
      }
      try {
        await bridge.call("cancel-compile", {});
      } catch (err) {
        compileCancelBtn.disabled = false;
        showBanner(`Cancel compile failed: ${/** @type {Error} */ (err).message}`, true);
      }
    });
  }

  return {
    stopPolling,
    resetUI() {
      if (compileStatus) {
        compileStatus.textContent = "";
      }
      if (compileErrors) {
        compileErrors.replaceChildren();
      }
    },
    updateDisabled(busy, hasState) {
      if (compileBtn) {
        compileBtn.disabled = busy || !hasState;
      }
    },
    populateYearFilter(years) {
      if (!compileYearFilter) {
        return;
      }
      const prev = compileYearFilter.value || "";
      const allowed = new Set(["", ...years]);
      compileYearFilter.replaceChildren();
      for (const [val, label] of [["", "All years"], ...years.map((y) => [y, y])]) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = label;
        compileYearFilter.appendChild(opt);
      }
      compileYearFilter.value = allowed.has(prev) ? prev : "";
    },
  };
}
