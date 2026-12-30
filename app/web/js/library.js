/**
 * Library / Re-date DOM controller for Camsplit Review.
 */

import {
  collectLibraryElements,
  createCompileController,
  resetLibraryEditorUI,
} from "./library_compile.js";
import {
  buildCompileRequest,
  buildRecategorizeRequest,
  clipFilePath,
  clipStreamUrl,
  createLibraryState,
  filterLibraryClips,
  formatCompileSummary,
  stageDateOverride,
  stageYearShift,
} from "./library_model.js";
import { extractWarnings } from "./stages.js";

export {
  buildCompileRequest,
  buildRecategorizeRequest,
  clipFilePath,
  clipStreamUrl,
  createLibraryState,
  filterLibraryClips,
  formatCompileSummary,
  stageDateOverride,
  stageYearShift,
};

/**
 * Wire up the top-level view switcher and Library / Re-date tab controls.
 * @param {{
 *   bridge: { call: (action: string, req?: Record<string, any>) => Promise<any> },
 *   showBanner: (text: string, isError?: boolean) => void,
 *   reviewToken: string | null,
 *   isLoopback: boolean,
 *   setBusy?: (busy: boolean, cancelable?: boolean) => void,
 *   isBusy?: () => boolean,
 *   initialLibrary?: string | null,
 *   initialTab?: string | null,
 *   confirmApply?: (message: string) => boolean,
 * }} ctx
 */
export function initLibraryController({
  bridge,
  showBanner,
  reviewToken,
  isLoopback,
  setBusy: hostSetBusy,
  isBusy: hostIsBusy,
  initialLibrary = null,
  initialTab = null,
  confirmApply,
}) {
  const dom = collectLibraryElements();
  const { cutTab, libTab, cutView, libView } = dom;
  if (!cutTab || !libTab || !cutView || !libView) {
    return;
  }
  const {
    dirInput, chooseBtn, loadBtn, yearSel, flagSel, searchInput, selectAll,
    tbody, videoEl, nativePreview, revealClipBtn, detailSummary, editDay,
    editTime, editUndated, stageDateBtn, shiftInput, stageShiftBtn, clearBtn,
    previewBtn, applyBtn, stagedCount, previewList,
  } = dom;

  /** @type {import("./library_model.js").LibraryState | null} */
  let state = null;
  let localBusy = false;

  const getBusy = () => (hostIsBusy ? hostIsBusy() : localBusy);
  /** @param {boolean} next @param {boolean} [cancelable] */
  const setBusy = (next, cancelable = false) => {
    localBusy = next;
    if (hostSetBusy) {
      hostSetBusy(next, cancelable);
    }
  };

  if (!reviewToken) {
    videoEl?.classList.add("hidden");
    nativePreview?.classList.remove("hidden");
  }

  const compiler = createCompileController({
    bridge,
    showBanner,
    isLoopback,
    getState: () => state,
    isBusy: getBusy,
    setBusy,
    onBusyChange: () => updateStagedSummary(),
  });

  const [cv, lv, ct, lt] = [cutView, libView, cutTab, libTab];

  /** @param {"cut" | "library"} tab */
  function setActiveTab(tab) {
    const isLib = tab === "library";
    if (!isLib && videoEl && typeof videoEl.pause === "function") videoEl.pause();
    cv.classList.toggle("hidden", isLib);
    lv.classList.toggle("hidden", !isLib);
    ct.classList.toggle("active-edit", !isLib);
    lt.classList.toggle("active-edit", isLib);
  }

  cutTab.addEventListener("click", () => setActiveTab("cut"));
  libTab.addEventListener("click", () => setActiveTab("library"));

  function updateStagedSummary() {
    const busy = getBusy();
    const ovCount = state ? Object.keys(state.overrides).length : 0;
    const shCount = state ? state.shifts.length : 0;
    if (stagedCount) {
      stagedCount.textContent = `${ovCount} override(s), ${shCount} shift(s) staged`;
    }
    const hasWork = ovCount > 0 || shCount > 0;
    if (previewBtn) previewBtn.disabled = busy || !hasWork;
    if (applyBtn) applyBtn.disabled = busy || !hasWork;
    for (const ctrl of [
      dirInput, chooseBtn, loadBtn, yearSel, flagSel, searchInput, selectAll,
      stageDateBtn, stageShiftBtn, clearBtn, editDay, editTime, editUndated, shiftInput,
    ]) {
      if (ctrl) ctrl.disabled = busy;
    }
    if (revealClipBtn) revealClipBtn.disabled = busy || !state?.activeKey;
    if (tbody && typeof tbody.querySelectorAll === "function") {
      for (const box of tbody.querySelectorAll('input[type="checkbox"]')) {
        /** @type {HTMLInputElement} */ (box).disabled = busy;
      }
    }
    compiler.updateDisabled(busy, Boolean(state));
  }

  function resetEditorUI() {
    resetLibraryEditorUI(dom);
    compiler.resetUI();
  }

  function populateYearFilter() {
    if (!state) {
      return;
    }
    if (yearSel) {
      const prev = yearSel.value || "all";
      const allowed = new Set(["all", "undated", ...state.years]);
      yearSel.replaceChildren();
      for (const [val, label] of [
        ["all", "All years"],
        ["undated", "Undated"],
        ...state.years.map((y) => [y, y]),
      ]) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = label;
        yearSel.appendChild(opt);
      }
      yearSel.value = allowed.has(prev) ? prev : "all";
    }
    compiler.populateYearFilter(state.years);
  }

  /** @param {import("./library_model.js").LibraryClip} clip */
  function selectPreviewClip(clip) {
    if (!state) {
      return;
    }
    state.activeKey = clip.key;
    const streamUrl = clipStreamUrl(clip, {
      reviewToken,
      categorizedDir: state.categorizedDir,
    });
    if (videoEl && streamUrl) {
      videoEl.src = streamUrl;
    }
    if (revealClipBtn) {
      revealClipBtn.disabled = getBusy();
    }
    if (detailSummary) {
      const parts = [
        `${clip.tag} — ${clip.filename}`,
        clip.scene ? `Scene: ${clip.scene}` : "",
        clip.title_text ? `Title: ${clip.title_text}` : "",
      ].filter(Boolean);
      detailSummary.textContent = parts.join("\n");
    }
    if (editDay) { editDay.value = clip.day || ""; }
    if (editTime) { editTime.value = clip.time || ""; }
    if (editUndated) { editUndated.checked = clip.day === null; }
  }

  if (revealClipBtn) {
    revealClipBtn.addEventListener("click", async () => {
      if (!state || !state.activeKey) {
        return;
      }
      const clip = state.clips.find((c) => c.key === state?.activeKey);
      if (!clip) {
        return;
      }
      try {
        await bridge.call("reveal", {
          path: clipFilePath(clip, state.categorizedDir),
        });
      } catch (err) {
        showBanner(`Could not reveal clip: ${/** @type {Error} */ (err).message}`, true);
      }
    });
  }

  function renderTable() {
    if (!tbody) {
      return;
    }
    tbody.replaceChildren();
    if (!state) {
      updateStagedSummary();
      return;
    }
    const filtered = filterLibraryClips(state.clips, {
      year: yearSel ? yearSel.value : "all",
      flag: flagSel ? flagSel.value : "all",
      query: searchInput ? searchInput.value : "",
    });
    for (const clip of filtered) {
      const tr = document.createElement("tr");
      tr.tabIndex = 0;
      tr.addEventListener("keydown", (ev) => {
        if (ev.target !== tr || (ev.key !== "Enter" && ev.key !== " ")) return;
        ev.preventDefault();
        selectPreviewClip(clip);
      });
      const tdCheck = document.createElement("td");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.selectedKeys.has(clip.key);
      cb.disabled = getBusy();
      cb.addEventListener("change", () => {
        if (!state) {
          return;
        }
        if (cb.checked) {
          state.selectedKeys.add(clip.key);
        } else {
          state.selectedKeys.delete(clip.key);
        }
      });
      tdCheck.appendChild(cb);
      tr.appendChild(tdCheck);
      for (const text of [
        clip.tag,
        clip.day || "undated",
        clip.time || "—",
        clip.flags.join(", ") || "none",
        clip.summary || clip.filename,
      ]) {
        const td = document.createElement("td");
        td.textContent = text;
        td.addEventListener("click", () => selectPreviewClip(clip));
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    updateStagedSummary();
  }

  /** @param {string} catDir */
  async function loadLibrary(catDir) {
    if (getBusy() || !catDir.trim()) {
      return;
    }
    setBusy(true);
    updateStagedSummary();
    showBanner("Loading categorized library…");
    try {
      const reply = await bridge.call("load-library", { categorized_dir: catDir.trim() });
      if (reply.exit !== 0) {
        showBanner(reply.report || "Could not load library.", true);
        return;
      }
      state = createLibraryState(reply.result);
      resetEditorUI();
      populateYearFilter();
      renderTable();
      showBanner(`Loaded library (${state.clips.length} clips).`);
    } catch (err) {
      showBanner(`Failed to load library: ${/** @type {Error} */ (err).message}`, true);
    } finally {
      setBusy(false);
      updateStagedSummary();
    }
  }

  if (chooseBtn && dirInput) {
    chooseBtn.addEventListener("click", async () => {
      if (getBusy()) {
        return;
      }
      setBusy(true);
      updateStagedSummary();
      try {
        const picked = await bridge.call("choose-folder", {});
        const p =
          picked && typeof picked.path === "string"
            ? picked.path
            : picked?.result && typeof picked.result.path === "string"
              ? picked.result.path
              : "";
        if (p) {
          dirInput.value = p;
        } else if (picked?.exit && picked.report) {
          showBanner(picked.report.trim(), true);
        }
      } catch (err) {
        showBanner(`Could not choose folder: ${/** @type {Error} */ (err).message}`, true);
      } finally {
        setBusy(false);
        updateStagedSummary();
      }
    });
  }
  if (loadBtn && dirInput) {
    loadBtn.addEventListener("click", () => void loadLibrary(dirInput.value));
  }
  for (const el of [yearSel, flagSel, searchInput]) {
    if (el) {
      el.addEventListener("input", renderTable);
      el.addEventListener("change", renderTable);
    }
  }
  if (selectAll) {
    selectAll.addEventListener("change", () => {
      if (!state) {
        return;
      }
      const visible = filterLibraryClips(state.clips, {
        year: yearSel ? yearSel.value : "all",
        flag: flagSel ? flagSel.value : "all",
        query: searchInput ? searchInput.value : "",
      });
      for (const clip of visible) {
        if (selectAll.checked) {
          state.selectedKeys.add(clip.key);
        } else {
          state.selectedKeys.delete(clip.key);
        }
      }
      renderTable();
    });
  }

  /** @returns {string[]} */
  function targetKeys() {
    if (!state) {
      return [];
    }
    if (state.selectedKeys.size > 0) {
      return Array.from(state.selectedKeys);
    }
    return state.activeKey ? [state.activeKey] : [];
  }

  if (stageDateBtn) {
    stageDateBtn.addEventListener("click", () => {
      if (!state || getBusy()) {
        return;
      }
      const res = stageDateOverride(state, targetKeys(), {
        day: editDay ? editDay.value : "",
        time: editTime ? editTime.value : "",
        undated: Boolean(editUndated && editUndated.checked),
      });
      if (!res.ok) {
        showBanner(res.error || "Invalid date override.", true);
        return;
      }
      updateStagedSummary();
      showBanner("Staged date override.");
    });
  }
  if (stageShiftBtn) {
    stageShiftBtn.addEventListener("click", () => {
      if (!state || getBusy()) {
        return;
      }
      const years = Number(shiftInput ? shiftInput.value : 0);
      const res = stageYearShift(state, targetKeys(), years);
      if (!res.ok) {
        showBanner(res.error || "Invalid year shift.", true);
        return;
      }
      updateStagedSummary();
      showBanner(`Staged year shift (${years > 0 ? `+${years}` : years}).`);
    });
  }
  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      if (!state || getBusy()) {
        return;
      }
      state.overrides = Object.create(null);
      state.shifts = [];
      if (previewList) {
        previewList.replaceChildren();
      }
      updateStagedSummary();
    });
  }

  /** @param {boolean} apply */
  async function runRecategorize(apply) {
    if (!state || getBusy()) {
      return;
    }
    if (apply) {
      const confirmFn =
        confirmApply ||
        (typeof window !== "undefined" && typeof window.confirm === "function"
          ? (msg) => window.confirm(msg)
          : () => true);
      if (
        !confirmFn(
          "Apply re-date changes in place? A backup of categorize.json will be created.",
        )
      ) {
        return;
      }
    }
    setBusy(true);
    updateStagedSummary();
    const action = apply ? "apply-recategorize" : "preview-recategorize";
    showBanner(apply ? "Applying re-date changes…" : "Previewing re-date changes…");
    try {
      const reply = await bridge.call(action, buildRecategorizeRequest(state));
      if (reply.exit !== 0) {
        showBanner(reply.report || "Recategorize failed.", true);
        return;
      }
      const changes = Array.isArray(reply.result.changes) ? reply.result.changes : [];
      if (previewList) {
        previewList.replaceChildren();
        for (const ch of changes) {
          const li = document.createElement("li");
          li.textContent = `${ch.old_relpath} -> ${ch.new_relpath}`;
          previewList.appendChild(li);
        }
      }
      if (apply && reply.result.library) {
        state = createLibraryState(reply.result.library);
        resetEditorUI();
        populateYearFilter();
        renderTable();
      }
      const warnings = extractWarnings(reply);
      const hasWarn = warnings.length > 0;
      const warnSuffix = hasWarn ? ` Warning: ${warnings.join("; ")}` : "";
      if (apply) {
        const backup =
          typeof reply.result.backup_path === "string" && reply.result.backup_path
            ? ` Backup: ${reply.result.backup_path}`
            : "";
        showBanner(`Applied ${changes.length} change(s).${backup}${warnSuffix}`, hasWarn);
      } else {
        showBanner(`Preview: ${changes.length} clip(s) will change.${warnSuffix}`, hasWarn);
      }
    } catch (err) {
      showBanner(`Recategorize failed: ${/** @type {Error} */ (err).message}`, true);
    } finally {
      setBusy(false);
      updateStagedSummary();
    }
  }

  if (previewBtn) {
    previewBtn.addEventListener("click", () => void runRecategorize(false));
  }
  if (applyBtn) {
    applyBtn.addEventListener("click", () => void runRecategorize(true));
  }

  if (initialLibrary && dirInput) {
    dirInput.value = initialLibrary;
  }
  if (initialTab === "library") {
    setActiveTab("library");
    if (initialLibrary) {
      void loadLibrary(initialLibrary);
    }
  }
  return { stopPolling: compiler.stopPolling, syncBusy: updateStagedSummary };
}
