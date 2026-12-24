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
 * Whether *state* has any unsaved boundary edits.
 * @param {ReturnType<typeof createReviewState> | null} state
 * @returns {boolean}
 */
export function hasPendingEdits(state) {
  return (
    state !== null &&
    (state.deleted.size > 0 || state.toggled.size > 0 || state.promoted.size > 0)
  );
}

/**
 * Build the `update-plan` request payload from *state*.
 * @param {ReturnType<typeof createReviewState>} state
 */
export function buildEditPayload(state) {
  return {
    run_dir: state.runDir,
    delete_indices: [...state.deleted].sort((a, b) => a - b),
    toggle_indices: [...state.toggled].sort((a, b) => a - b),
    promote_indices: [...state.promoted].sort((a, b) => a - b),
  };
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
