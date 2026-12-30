/**
 * Pure state, filtering, override/shift staging, and stream URL helpers for Library / Re-date.
 */

const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const TIME_RE = /^(\d{2}):(\d{2})$/;

/**
 * @typedef {{
 *   key: string,
 *   tag: string,
 *   tape: string,
 *   index: number,
 *   relpath: string,
 *   filename: string,
 *   year: string | null,
 *   day: string | null,
 *   time: string | null,
 *   flags: string[],
 *   override: boolean,
 *   summary: string,
 *   scene: string,
 *   title_text: string,
 *   duration: number,
 * }} LibraryClip
 */

/**
 * @typedef {{
 *   categorizedDir: string,
 *   clips: LibraryClip[],
 *   years: string[],
 *   flagCounts: Record<string, number>,
 *   selectedKeys: Set<string>,
 *   activeKey: string | null,
 *   overrides: Record<string, Record<string, any>>,
 *   shifts: string[],
 * }} LibraryState
 */

/**
 * Build mutable UI state from a `load-library` backend result.
 * @param {Record<string, any>} data
 * @returns {LibraryState}
 */
export function createLibraryState(data) {
  return {
    categorizedDir: String(data.categorized_dir || ""),
    clips: Array.isArray(data.clips) ? data.clips : [],
    years: Array.isArray(data.years) ? data.years : [],
    flagCounts:
      data.flag_counts && typeof data.flag_counts === "object" ? data.flag_counts : {},
    selectedKeys: new Set(),
    activeKey: null,
    overrides: Object.create(null),
    shifts: [],
  };
}

/**
 * Filter library clips by year (`all`, `undated`, or `YYYY`), flag, and search query.
 * @param {LibraryClip[]} clips
 * @param {{ year: string, flag: string, query: string }} filters
 * @returns {LibraryClip[]}
 */
export function filterLibraryClips(clips, { year, flag, query }) {
  const q = query.trim().toLowerCase();
  return clips.filter((clip) => {
    if (year === "undated") {
      if (clip.year !== null) {
        return false;
      }
    } else if (year !== "all" && clip.year !== year) {
      return false;
    }
    if (flag !== "all" && !clip.flags.includes(flag)) {
      return false;
    }
    if (q) {
      const hay = `${clip.tag} ${clip.filename} ${clip.summary} ${clip.scene} ${clip.tape}`.toLowerCase();
      if (!hay.includes(q)) {
        return false;
      }
    }
    return true;
  });
}

/**
 * Validate and stage a date/time or undated override for *keys*.
 * @param {LibraryState} state
 * @param {string[]} keys
 * @param {{ day: string, time: string, undated: boolean }} input
 * @returns {{ ok: boolean, error?: string }}
 */
export function stageDateOverride(state, keys, { day, time, undated }) {
  if (!keys.length) {
    return { ok: false, error: "Select at least one clip first." };
  }
  /** @type {Record<string, any>} */
  let entry;
  if (undated) {
    entry = { undated: true };
  } else {
    const cleanDay = day.trim();
    if (!DAY_RE.test(cleanDay)) {
      return { ok: false, error: "Date must be YYYY-MM-DD." };
    }
    const [y, mo, d] = cleanDay.split("-").map(Number);
    const check = new Date(Date.UTC(y, mo - 1, d));
    if (
      check.getUTCFullYear() !== y ||
      check.getUTCMonth() !== mo - 1 ||
      check.getUTCDate() !== d
    ) {
      return { ok: false, error: "Date is not a valid calendar date." };
    }
    const cleanTime = time.trim();
    if (cleanTime) {
      const m = TIME_RE.exec(cleanTime);
      if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) {
        return { ok: false, error: "Time must be 24-hour HH:MM." };
      }
      entry = { day: cleanDay, time: cleanTime };
    } else {
      entry = { day: cleanDay };
    }
  }
  for (const key of keys) {
    state.overrides[key] = entry;
  }
  return { ok: true };
}

/**
 * Validate and stage a signed year shift for *keys* (cumulative per clip tag).
 * @param {LibraryState} state
 * @param {string[]} keys
 * @param {number} years
 * @returns {{ ok: boolean, error?: string }}
 */
export function stageYearShift(state, keys, years) {
  if (!keys.length) {
    return { ok: false, error: "Select at least one clip to shift." };
  }
  if (!Number.isInteger(years) || years === 0) {
    return { ok: false, error: "Year shift must be a non-zero whole number." };
  }
  const byKey = new Map(state.clips.map((c) => [c.key, c]));
  /** @type {Map<string, number>} */
  const totals = new Map();
  for (const spec of state.shifts) {
    const idx = spec.lastIndexOf(":");
    if (idx > 0) {
      const tag = spec.slice(0, idx);
      const delta = Number(spec.slice(idx + 1));
      if (Number.isInteger(delta)) {
        totals.set(tag, (totals.get(tag) || 0) + delta);
      }
    }
  }
  for (const key of keys) {
    const clip = byKey.get(key);
    if (clip) {
      const next = (totals.get(clip.tag) || 0) + years;
      if (next === 0) {
        totals.delete(clip.tag);
      } else {
        totals.set(clip.tag, next);
      }
    }
  }
  state.shifts = Array.from(totals.entries()).map(
    ([tag, delta]) => `${tag}:${delta > 0 ? `+${delta}` : String(delta)}`,
  );
  return { ok: true };
}

/**
 * Build the request payload for `preview-recategorize` / `apply-recategorize`.
 * @param {LibraryState} state
 * @returns {{ categorized_dir: string, overrides: Record<string, Record<string, any>>, shifts: string[] }}
 */
export function buildRecategorizeRequest(state) {
  return {
    categorized_dir: state.categorizedDir,
    overrides: { ...state.overrides },
    shifts: [...state.shifts],
  };
}

/**
 * Build the `<video>` stream URL in loopback mode, or `null` in native PageAppLive mode
 * (where `default-src 'self'` blocks `file://` media URLs).
 * @param {LibraryClip} clip
 * @param {{ reviewToken: string | null, categorizedDir: string }} opts
 * @returns {string | null}
 */
export function clipStreamUrl(clip, { reviewToken }) {
  if (!reviewToken) {
    return null;
  }
  const encodedRel = clip.relpath
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("%2F");
  return `/api/clip?path=${encodedRel}&token=${encodeURIComponent(reviewToken)}`;
}

/**
 * Build the local filesystem path for a clip (used by the native `reveal` action).
 * @param {LibraryClip} clip
 * @param {string} categorizedDir
 * @returns {string}
 */
export function clipFilePath(clip, categorizedDir) {
  const base = categorizedDir.replace(/\/+$/, "");
  return `${base}/${clip.relpath}`;
}

/**
 * Validate and build a `compile-library` request payload from UI controls.
 * @param {LibraryState} state
 * @param {{
 *   day: boolean,
 *   month: boolean,
 *   year: boolean,
 *   overlay: string,
 *   yearFilter: string,
 *   chapters?: boolean,
 * }} opts
 * @returns {{
 *   ok: boolean,
 *   error?: string,
 *   request?: {
 *     categorized_dir: string,
 *     groups: string[],
 *     overlay: string,
 *     chapters: boolean,
 *     year: string,
 *   },
 * }}
 */
export function buildCompileRequest(state, { day, month, year, overlay, yearFilter, chapters = true }) {
  /** @type {string[]} */
  const groups = [];
  if (day) {
    groups.push("day");
  }
  if (month) {
    groups.push("month");
  }
  if (year) {
    groups.push("year");
  }
  if (!groups.length) {
    return { ok: false, error: "Select at least one group (Day, Month, or Year)." };
  }
  return {
    ok: true,
    request: {
      categorized_dir: state.categorizedDir,
      groups,
      overlay: overlay || "date-card",
      chapters: Boolean(chapters),
      year: yearFilter || "",
    },
  };
}

/**
 * Format a `compile-library` result envelope into a summary line and error list.
 * @param {Record<string, any>} result
 * @returns {{ text: string, errors: string[] }}
 */
export function formatCompileSummary(result) {
  const passed = Number(result.passed || 0);
  const failed = Number(result.failed || 0);
  const outDir = String(result.out_dir || "");
  const units = Array.isArray(result.units) ? result.units : [];
  /** @type {string[]} */
  const errors = [];
  for (const unit of units) {
    if (unit && unit.status !== "ok") {
      errors.push(`${unit.kind} ${unit.key}: ${unit.error || "failed"}`);
    }
  }
  /** @type {string[]} */
  const skippedParts = [];
  const byReason =
    result.skipped_by_reason && typeof result.skipped_by_reason === "object"
      ? result.skipped_by_reason
      : null;
  if (byReason && Object.keys(byReason).length > 0) {
    for (const [reason, count] of Object.entries(byReason)) {
      if (Number(count) > 0) {
        skippedParts.push(`${Number(count)} ${reason}`);
      }
    }
  } else {
    const skipped = Number(result.skipped_undated || 0);
    if (skipped > 0) {
      skippedParts.push(`${skipped} undated`);
    }
  }
  const skippedPart = skippedParts.length > 0 ? `, ${skippedParts.join(", ")} skipped` : "";
  const text = `${passed} passed, ${failed} failed${skippedPart}${outDir ? ` -> ${outDir}` : ""}`;
  return { text, errors };
}
