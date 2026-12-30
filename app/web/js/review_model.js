/**
 * Pure state and validation helpers for interactive cut review and preflight diagnostics.
 */

const VALID_STATUSES = new Set(["ok", "warn", "fail"]);
const JPEG_DATA_URI_PREFIX = "data:image/jpeg;base64,";

/**
 * Create mutable UI selection state for a loaded run.
 * @param {Record<string, any>} runData
 */
export function createReviewState(runData) {
  return {
    runDir: String(runData.run_dir),
    data: runData,
    /** @type {Set<number>} */
    deleted: new Set(),
    /** @type {Set<number>} */
    toggled: new Set(),
    /** @type {Set<number>} */
    promoted: new Set(),
    /** @type {number[]} */
    manualCuts: [],
    /** @type {Map<number, {start: number, end: number}>} */
    boundaryEdits: new Map(),
    /** @type {Map<number, {trim_head: number, trim_tail: number}>} */
    clipTrims: new Map(),
  };
}

/**
 * Toggle a boundary's pending demotion, clearing any delete mark on that index.
 * @param {ReturnType<typeof createReviewState>} state
 * @param {number} index
 */
export function toggleBoundarySelection(state, index) {
  if (state.toggled.has(index)) {
    state.toggled.delete(index);
  } else {
    state.deleted.delete(index);
    state.boundaryEdits.delete(index);
    state.toggled.add(index);
  }
}

/**
 * Toggle a boundary's pending deletion, clearing any toggle mark on that index.
 * @param {ReturnType<typeof createReviewState>} state
 * @param {number} index
 */
export function deleteBoundarySelection(state, index) {
  if (state.deleted.has(index)) {
    state.deleted.delete(index);
  } else {
    state.toggled.delete(index);
    state.boundaryEdits.delete(index);
    state.deleted.add(index);
  }
}

/**
 * Toggle a rejected candidate's pending promotion into a boundary.
 * @param {ReturnType<typeof createReviewState>} state
 * @param {number} index
 */
export function promoteRejectedSelection(state, index) {
  if (state.promoted.has(index)) {
    state.promoted.delete(index);
  } else {
    state.promoted.add(index);
  }
}

/**
 * Stage a manual cut timestamp in seconds (deduplicated, sorted).
 * @param {ReturnType<typeof createReviewState>} state
 * @param {number} seconds
 */
export function stageManualCut(state, seconds) {
  const rounded = Math.round(seconds * 1000) / 1000;
  if (!state.manualCuts.includes(rounded)) {
    state.manualCuts.push(rounded);
    state.manualCuts.sort((a, b) => a - b);
  }
}

/**
 * Remove a staged manual cut timestamp.
 * @param {ReturnType<typeof createReviewState>} state
 * @param {number} seconds
 */
export function removeManualCut(state, seconds) {
  state.manualCuts = state.manualCuts.filter((t) => t !== seconds);
}

/**
 * Stage edited start/end seconds for boundary *index*.
 * @param {ReturnType<typeof createReviewState>} state
 * @param {number} index
 * @param {number} start
 * @param {number} end
 */
export function setBoundaryEdit(state, index, start, end) {
  state.boundaryEdits.set(index, { start, end });
}

/**
 * Stage head/tail trim seconds for 1-based clip *index*.
 * @param {ReturnType<typeof createReviewState>} state
 * @param {number} index
 * @param {number} trimHead
 * @param {number} trimTail
 */
export function setClipTrim(state, index, trimHead, trimTail) {
  state.clipTrims.set(index, { trim_head: trimHead, trim_tail: trimTail });
}

/**
 * Whether *state* has any unsaved boundary, cut, or trim edits.
 * @param {ReturnType<typeof createReviewState> | null} state
 * @returns {boolean}
 */
export function hasPendingEdits(state) {
  return (
    state !== null &&
    (state.deleted.size > 0 ||
      state.toggled.size > 0 ||
      state.promoted.size > 0 ||
      state.manualCuts.length > 0 ||
      state.boundaryEdits.size > 0 ||
      state.clipTrims.size > 0)
  );
}

/**
 * Build the `update-plan` request payload from *state*.
 * @param {ReturnType<typeof createReviewState>} state
 */
export function buildEditPayload(state) {
  /** @type {Record<string, any>} */
  const payload = {
    run_dir: state.runDir,
    delete_indices: [...state.deleted].sort((a, b) => a - b),
    toggle_indices: [...state.toggled].sort((a, b) => a - b),
    promote_indices: [...state.promoted].sort((a, b) => a - b),
  };
  if (state.manualCuts.length > 0) {
    payload.add_cuts = [...state.manualCuts];
  }
  if (state.boundaryEdits.size > 0) {
    payload.boundary_edits = [...state.boundaryEdits.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([index, span]) => ({ index, start: span.start, end: span.end }));
  }
  if (state.clipTrims.size > 0) {
    payload.clip_trims = [...state.clipTrims.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([index, trims]) => ({
        index,
        trim_head: trims.trim_head,
        trim_tail: trims.trim_tail,
      }));
  }
  return payload;
}

/**
 * Parse a non-negative timestamp in seconds or `MM:SS(.mmm)` / `HH:MM:SS(.mmm)`.
 * @param {string} raw
 * @returns {number | null}
 */
export function parseTimestamp(raw) {
  const trimmed = String(raw ?? "").trim();
  if (!trimmed) {
    return null;
  }
  if (/^\d+(?:\.\d+)?$/.test(trimmed)) {
    const val = Number(trimmed);
    return Number.isFinite(val) && val >= 0 ? val : null;
  }
  const parts = trimmed.split(":");
  if (parts.length !== 2 && parts.length !== 3) {
    return null;
  }
  const [hoursRaw, minsRaw, secsRaw] =
    parts.length === 3 ? parts : ["0", parts[0], parts[1]];
  if (
    !/^\d+$/.test(hoursRaw) ||
    !/^\d{1,2}$/.test(minsRaw) ||
    !/^\d{1,2}(?:\.\d+)?$/.test(secsRaw)
  ) {
    return null;
  }
  const hours = Number(hoursRaw);
  const mins = Number(minsRaw);
  const secs = Number(secsRaw);
  if (mins >= 60 || secs >= 60) {
    return null;
  }
  const total = hours * 3600 + mins * 60 + secs;
  return Number.isFinite(total) ? total : null;
}

/**
 * Parse a CRF input string; returns an integer in 0..51 or null when invalid/blank.
 * @param {string} raw
 * @returns {number | null}
 */
export function parseCrf(raw) {
  const trimmed = String(raw ?? "").trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const value = Number(trimmed);
  return Number.isInteger(value) && value >= 0 && value <= 51 ? value : null;
}

/**
 * Collect optional non-empty path/model settings from DOM inputs.
 * @param {Record<string, any>} els
 * @param {boolean} includeWork
 */
export function collectOptionalPaths(els, includeWork) {
  /** @type {Record<string, string>} */
  const out = {};
  const entries = [
    ["work", els.optWork],
    ["whisper_model", els.optWhisper],
    ["vad_model", els.optVad],
    ["ollama_models", els.optOllama],
    ["caption_model", els.optCaption],
  ];
  for (const [key, input] of entries) {
    if (key === "work" && !includeWork) {
      continue;
    }
    const val = input && typeof input.value === "string" ? input.value.trim() : "";
    if (val) {
      out[key] = val;
    }
  }
  return out;
}

/**
 * Whether *src* is a safe inline JPEG data URI.
 * @param {unknown} src
 * @returns {boolean}
 */
export function isSafeJpegDataUri(src) {
  return typeof src === "string" && src.startsWith(JPEG_DATA_URI_PREFIX);
}

/**
 * Restrict a doctor check status to the allowlisted CSS token set (`ok`, `warn`, `fail`).
 * @param {unknown} status
 * @returns {"ok" | "warn" | "fail"}
 */
export function normalizeStatus(status) {
  if (typeof status === "string" && VALID_STATUSES.has(status)) {
    return /** @type {"ok" | "warn" | "fail"} */ (status);
  }
  return "fail";
}

/**
 * Tally doctor check statuses and detect whether any check offers the setup-models fix.
 * @param {Array<Record<string, any>>} checks
 */
export function summarizeDoctorChecks(checks) {
  let ok = 0;
  let warn = 0;
  let fail = 0;
  let hasSetupModelsFix = false;
  for (const item of checks) {
    const status = normalizeStatus(item.status);
    if (status === "ok") {
      ok += 1;
    } else if (status === "warn") {
      warn += 1;
    } else {
      fail += 1;
    }
    if (item.fix_action === "setup-models") {
      hasSetupModelsFix = true;
    }
  }
  return { ok, warn, fail, hasSetupModelsFix };
}
