/**
 * DOM element lookups for Camsplit Review.
 */

/**
 * Require a DOM element by id.
 * @param {string} id
 * @returns {HTMLElement}
 */
export function requireEl(id) {
  const el = document.getElementById(id);
  if (!el) {
    throw new Error(`Missing required element #${id}`);
  }
  return el;
}

/**
 * Look up an optional DOM element by id (supports minimal unit-test fakes).
 * @param {string} id
 * @returns {HTMLElement | null}
 */
export function optEl(id) {
  return document.getElementById(id);
}

/**
 * Collect required and optional DOM references once at startup.
 */
export function collectElements() {
  return {
    summary: requireEl("run-summary"),
    banner: requireEl("status-banner"),
    bannerText: optEl("status-banner-text"),
    bannerDismissBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-banner-dismiss")),
    pathsSection: /** @type {HTMLDetailsElement | null} */ (optEl("paths-section")),
    optWork: /** @type {HTMLInputElement | null} */ (optEl("opt-work")),
    optWhisper: /** @type {HTMLInputElement | null} */ (optEl("opt-whisper")),
    optVad: /** @type {HTMLInputElement | null} */ (optEl("opt-vad")),
    optOllama: /** @type {HTMLInputElement | null} */ (optEl("opt-ollama")),
    optCaption: /** @type {HTMLInputElement | null} */ (optEl("opt-caption")),
    optKeepDest: /** @type {HTMLInputElement | null} */ (optEl("opt-keep-dest")),
    pickWorkBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-pick-work")),
    pickWhisperBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-pick-whisper")),
    pickVadBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-pick-vad")),
    pickOllamaBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-pick-ollama")),
    pickKeepDestBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-pick-keep-dest")),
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
    manualCutsList: optEl("manual-cuts-list"),
    manualCutInput: /** @type {HTMLInputElement | null} */ (optEl("manual-cut-input")),
    addCutBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-add-cut")),
    rejectedSection: requireEl("rejected-section"),
    rejectedList: requireEl("rejected-list"),
    droppedSection: optEl("dropped-section"),
    droppedList: optEl("dropped-list"),
    applyEditsBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-apply-edits")),
    cutBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-cut")),
    revealBtn: /** @type {HTMLButtonElement} */ (requireEl("btn-reveal-clips")),
    cleanModeSelect: /** @type {HTMLSelectElement | null} */ (optEl("clean-mode-select")),
    categorizeToggle: /** @type {HTMLInputElement | null} */ (optEl("cut-categorize-toggle")),
    cleanClipsBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-clean-clips")),
    categorizeClipsBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-categorize-clips")),
    replanRunBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-replan-run")),
    compareVideoBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-compare-video")),
    compareAudioBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-compare-audio")),
    keepOutputsBtn: /** @type {HTMLButtonElement | null} */ (optEl("btn-keep-outputs")),
    tapeInput: /** @type {HTMLInputElement} */ (requireEl("tape-path")),
    crfInput: /** @type {HTMLInputElement} */ (requireEl("crf-input")),
    presetSelect: /** @type {HTMLSelectElement} */ (requireEl("preset-select")),
    bitrateInput: /** @type {HTMLInputElement} */ (requireEl("bitrate-input")),
  };
}
