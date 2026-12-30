/**
 * Pure state, selection, filtering, template, and validation helpers for the Dock Web UI.
 * Zero DOM or host I/O; every function is deterministic and unit-tested directly.
 */

export const ACTIVE_POLL_MS = 1000;
export const IDLE_POLL_MS = 5000;

/**
 * Return queued jobs array (`waiting` or `pending`) from a status payload.
 * @param {Record<string, any> | null | undefined} status
 * @returns {Record<string, any>[]}
 */
function queuedJobs(status) {
  if (Array.isArray(status?.waiting)) {
    return status.waiting;
  }
  if (Array.isArray(status?.pending)) {
    return status.pending;
  }
  return [];
}

/**
 * Return adaptive polling interval: 1000ms while active/queued, 5000ms when idle.
 * @param {Record<string, any> | null | undefined} status
 * @returns {number}
 */
export function computePollIntervalMs(status) {
  if (!status) {
    return IDLE_POLL_MS;
  }
  if (
    status.running != null ||
    status.draining === true ||
    queuedJobs(status).length > 0
  ) {
    return ACTIVE_POLL_MS;
  }
  return IDLE_POLL_MS;
}

/**
 * Select the job to display: focus -> current -> running -> first pending -> first history -> null.
 * @param {Record<string, any> | null | undefined} status
 * @param {string | null | undefined} currentSelectedId
 * @param {string | null | undefined} focusJobId
 * @returns {string | null}
 */
export function selectInitialOrFocusedJob(status, currentSelectedId, focusJobId) {
  if (!status) {
    return null;
  }
  const runningId = status.running?.job_id ?? null;
  const pending = queuedJobs(status);
  const history = Array.isArray(status.history) ? status.history : [];
  /** @type {Set<string>} */
  const allIds = new Set(runningId ? [runningId] : []);
  for (const list of [pending, history]) {
    for (const job of list) {
      if (job?.job_id) {
        allIds.add(job.job_id);
      }
    }
  }
  if (focusJobId && allIds.has(focusJobId)) {
    return focusJobId;
  }
  if (currentSelectedId && allIds.has(currentSelectedId)) {
    return currentSelectedId;
  }
  return runningId || pending[0]?.job_id || history[0]?.job_id || null;
}

/**
 * Locate a job object by id across running, waiting/pending, and history.
 * @param {Record<string, any> | null | undefined} status
 * @param {string | null | undefined} jobId
 * @returns {Record<string, any> | null}
 */
export function findJobById(status, jobId) {
  if (!status || !jobId) {
    return null;
  }
  if (status.running?.job_id === jobId) {
    return status.running;
  }
  const history = Array.isArray(status.history) ? status.history : [];
  for (const list of [queuedJobs(status), history]) {
    const hit = list.find((job) => job?.job_id === jobId);
    if (hit) {
      return hit;
    }
  }
  return null;
}

/**
 * Classify a job's status badge kind.
 * @param {Record<string, any>} job
 * @param {string | null} [runningId]
 * @param {Set<string>} [pendingIds]
 * @returns {"running" | "pending" | "ok" | "stopped" | "failed" | "refused"}
 */
export function jobStatusKind(job, runningId = null, pendingIds = new Set()) {
  if (job?.job_id && job.job_id === runningId) {
    return "running";
  }
  if (job?.job_id && pendingIds.has(job.job_id)) {
    return "pending";
  }
  const explicit =
    typeof job?.status === "string" ? job.status.toLowerCase() : "";
  if (
    explicit === "ok" ||
    explicit === "failed" ||
    explicit === "stopped" ||
    explicit === "refused"
  ) {
    return explicit;
  }
  const code = job?.exit_code;
  if (code === 0) {
    return "ok";
  }
  if (code === -4 || code === 130 || code === 143 || code === -15) {
    return "stopped";
  }
  if (code === -3) {
    return "refused";
  }
  return "failed";
}

/**
 * Read a dotted path like `after.check.flags` from a nested object.
 * @param {unknown} obj
 * @param {string} dottedPath
 * @returns {any}
 */
export function readDottedValue(obj, dottedPath) {
  if (!dottedPath) {
    return obj;
  }
  let node = /** @type {any} */ (obj);
  for (const part of dottedPath.split(".")) {
    if (node === null || node === undefined || typeof node !== "object") {
      return undefined;
    }
    node = node[part];
  }
  return node;
}

/**
 * Extract a numeric metric from `job.values` or `record`.
 * @param {Record<string, any>} job
 * @param {Record<string, any> | null} record
 * @param {string} field
 * @returns {number}
 */
function numericField(job, record, field) {
  const candidate =
    job?.values?.[field] ?? (record ? readDottedValue(record, field) : undefined);
  if (candidate !== undefined && candidate !== null && candidate !== "") {
    const parsed = Number(candidate);
    if (!Number.isNaN(parsed)) {
      return parsed;
    }
  }
  return 0;
}

/**
 * Evaluate a manifest `offer_when` rule (including `because` overrides).
 * @param {Record<string, any> | null | undefined} offerWhen
 * @param {Record<string, any>} job
 * @param {Record<string, any> | null} record
 * @returns {{ offered: boolean, reason: string | null }}
 */
export function evaluateOfferWhen(offerWhen, job, record) {
  if (!offerWhen) {
    return { offered: true, reason: null };
  }
  if (numericField(job, record, offerWhen.field) > Number(offerWhen.above ?? 0)) {
    return { offered: true, reason: null };
  }
  const becauseList = Array.isArray(offerWhen.because) ? offerWhen.because : [];
  for (const clause of becauseList) {
    if (numericField(job, record, clause.field) > Number(clause.above ?? 0)) {
      return { offered: false, reason: clause.reason ?? null };
    }
  }
  return { offered: false, reason: offerWhen.reason ?? null };
}

/**
 * Filter manifest item actions applicable to a finished job and its loaded record.
 * @param {Record<string, any>[] | null | undefined} manifestActions
 * @param {Record<string, any> | null | undefined} job
 * @param {Record<string, any> | null} record
 * @returns {Record<string, any>[]}
 */
export function filterOfferedActions(manifestActions, job, record) {
  if (!Array.isArray(manifestActions) || !job || !job.item) {
    return [];
  }
  const jobAction = String(job.action || "run");
  return manifestActions.filter((action) => {
    if (!action || action.scope === "global") {
      return false;
    }
    const on = action.offered_on;
    const matches =
      on === "*" ||
      (Array.isArray(on) && (on.includes("*") || on.includes(jobAction)));
    return matches && evaluateOfferWhen(action.offer_when, job, record).offered;
  });
}

/**
 * Group settings specs in manifest declaration order with initial collapsed state.
 * @param {Record<string, any>[] | null | undefined} settings
 * @param {string[] | null | undefined} collapsedGroups
 * @returns {Array<{ group: string, collapsed: boolean, items: Record<string, any>[] }>}
 */
export function groupSettingsSpecs(settings, collapsedGroups) {
  if (!Array.isArray(settings)) {
    return [];
  }
  const collapsed = new Set(
    Array.isArray(collapsedGroups) ? collapsedGroups : [],
  );
  /** @type {Map<string, { group: string, collapsed: boolean, items: Record<string, any>[] }>} */
  const groups = new Map();
  for (const spec of settings) {
    const groupName = String(spec.group || "General");
    let bucket = groups.get(groupName);
    if (!bucket) {
      bucket = { group: groupName, collapsed: collapsed.has(groupName), items: [] };
      groups.set(groupName, bucket);
    }
    bucket.items.push(spec);
  }
  return Array.from(groups.values());
}

/**
 * Extract the leaf display name from a local Windows or POSIX path.
 * @param {string | null | undefined} itemPath
 * @returns {string}
 */
export function itemDisplayName(itemPath) {
  if (!itemPath) {
    return "Global";
  }
  const trimmed = String(itemPath).replace(/[\\/]+$/, "");
  const parts = trimmed.split(/[\\/]/);
  return parts[parts.length - 1] || String(itemPath);
}

/**
 * Return the directory for an item path (parent if it looks like a file, else itself).
 * @param {string | null | undefined} itemPath
 * @returns {string}
 */
export function itemDirectory(itemPath) {
  if (!itemPath) {
    return "";
  }
  const trimmed = String(itemPath).replace(/[\\/]+$/, "");
  const lastSep = Math.max(trimmed.lastIndexOf("\\"), trimmed.lastIndexOf("/"));
  const leaf = lastSep >= 0 ? trimmed.slice(lastSep + 1) : trimmed;
  return leaf.includes(".") && lastSep > 0 ? trimmed.slice(0, lastSep) : trimmed;
}

/**
 * Interpolate `{key}` and `{key:singular|plural}` placeholders cleanly.
 * @param {string} template
 * @param {Record<string, any>} values
 * @returns {string}
 */
export function formatTemplate(template, values) {
  return String(template).replace(
    /\{([A-Za-z0-9_]+)(?::([^|}]+)\|([^}]+))?\}/g,
    (_match, key, singular, plural) => {
      const raw = values?.[key];
      if (singular !== undefined && plural !== undefined) {
        return Number(raw) === 1 ? singular : plural;
      }
      return raw === undefined || raw === null ? "" : String(raw);
    },
  );
}

/**
 * Compute determinate percentage (0..100) or indeterminate `null` plus display label.
 * @param {Record<string, any> | null | undefined} running
 * @returns {{ pct: number | null, label: string }}
 */
export function formatProgress(running) {
  const label = String(running?.progress || "Working…");
  const pv = running?.progress_values;
  const done = Number(pv?.done);
  const total = Number(pv?.total);
  if (Number.isFinite(done) && Number.isFinite(total) && total > 0) {
    return {
      pct: Math.max(0, Math.min(100, Math.round((done / total) * 100))),
      label,
    };
  }
  return { pct: null, label };
}

/**
 * Evaluate manifest callouts for a selected job and record.
 * @param {Record<string, any> | null | undefined} actionSpec
 * @param {Record<string, any> | null | undefined} job
 * @param {Record<string, any> | null} record
 * @returns {Array<{ tone: string, text: string, action: string | null }>}
 */
export function extractCallouts(actionSpec, job, record) {
  const specs = actionSpec?.callouts;
  if (!Array.isArray(specs) || !job) {
    return [];
  }
  const values = { ...(record || {}), ...(job.values || {}) };
  /** @type {Array<{ tone: string, text: string, action: string | null }>} */
  const out = [];
  for (const spec of specs) {
    if (numericField(job, record, spec.field) <= Number(spec.above ?? 0)) {
      continue;
    }
    const hasMissing = Array.from(
      String(spec.text).matchAll(/\{([A-Za-z0-9_]+)\}/g),
    ).some((m) => values[m[1]] === undefined || values[m[1]] === "");
    const chosen =
      hasMissing && spec.fallback_text ? spec.fallback_text : spec.text;
    out.push({
      tone: String(spec.tone || "info"),
      text: formatTemplate(chosen, values),
      action: spec.action ? String(spec.action) : null,
    });
  }
  return out;
}

/**
 * Render one reason spec against a track object.
 * @param {Record<string, any>} track
 * @param {{ path: string, text: string }} reasonSpec
 * @returns {string[]}
 */
function formatTrackReasons(track, reasonSpec) {
  const val = readDottedValue(track, reasonSpec.path);
  if (val === undefined || val === null || val === "") {
    return [];
  }
  if (Array.isArray(val)) {
    return val
      .map((item) =>
        typeof item === "object" && item !== null
          ? formatTemplate(reasonSpec.text, item)
          : formatTemplate(reasonSpec.text, { line: item }),
      )
      .filter(Boolean);
  }
  if (typeof val === "object") {
    const rendered = formatTemplate(reasonSpec.text, val).trim();
    return rendered ? [rendered] : [];
  }
  return [formatTemplate(reasonSpec.text, { line: val })];
}

/**
 * Parse a loaded job record into a displayable tracks table model.
 * @param {Record<string, any> | null | undefined} tracksSpec
 * @param {Record<string, any> | null | undefined} record
 * @returns {{ detailHeaders: string[], rows: Array<Record<string, any>>, runNotes: string[], runErrors: string[] } | null}
 */
export function extractTracksView(tracksSpec, record) {
  if (!tracksSpec || !record || typeof record !== "object") {
    return null;
  }
  if (
    tracksSpec.schema &&
    readDottedValue(record, tracksSpec.schema.field) !== tracksSpec.schema.equals
  ) {
    return null;
  }
  const list = readDottedValue(record, tracksSpec.list);
  if (!Array.isArray(list)) {
    return null;
  }
  const details = Array.isArray(tracksSpec.details) ? tracksSpec.details : [];
  const overrides = Array.isArray(tracksSpec.overrides) ? tracksSpec.overrides : [];
  const reasonsSpecs = Array.isArray(tracksSpec.reasons) ? tracksSpec.reasons : [];
  const lookIf = Array.isArray(tracksSpec.look_if_nonempty)
    ? tracksSpec.look_if_nonempty
    : [];
  const outcomesMap = tracksSpec.outcomes || {};
  const notesMap = tracksSpec.notes || {};

  const rows = list.map((track) => {
    const name = String(readDottedValue(track, tracksSpec.name) ?? "");
    let outcome = String(readDottedValue(track, tracksSpec.outcome) ?? "");
    let tone = String(outcomesMap[outcome] || "quiet");
    for (const ov of overrides) {
      if (readDottedValue(track, ov.path) === ov.equals) {
        outcome = String(ov.outcome);
        tone = String(ov.tone);
        break;
      }
    }
    for (const checkPath of lookIf) {
      const checkVal = readDottedValue(track, checkPath);
      if (Array.isArray(checkVal) ? checkVal.length > 0 : Boolean(checkVal)) {
        tone = "look";
      }
    }
    const detailValues = details.map(([, path]) => {
      const v = readDottedValue(track, path);
      return v === undefined || v === null ? "" : String(v);
    });
    /** @type {string[]} */
    const reasons = [];
    for (const rSpec of reasonsSpecs) {
      reasons.push(...formatTrackReasons(track, rSpec));
    }
    const rawChanges = tracksSpec.changes
      ? readDottedValue(track, tracksSpec.changes)
      : null;
    return {
      name,
      outcome,
      tone,
      detailValues,
      reasons,
      changes: Array.isArray(rawChanges) ? rawChanges.map(String) : [],
      note: notesMap[outcome] ? String(notesMap[outcome]) : "",
    };
  });

  const rawNotes = tracksSpec.run_notes ? readDottedValue(record, tracksSpec.run_notes) : null;
  const rawErrors = tracksSpec.run_errors ? readDottedValue(record, tracksSpec.run_errors) : null;
  return {
    detailHeaders: details.map(([title]) => String(title)),
    rows,
    runNotes: Array.isArray(rawNotes) ? rawNotes.map(String) : [],
    runErrors: Array.isArray(rawErrors) ? rawErrors.map(String) : [],
  };
}

/**
 * Validate a single setting input value against its manifest spec.
 * @param {Record<string, any>} spec
 * @param {any} rawValue
 * @returns {string | null}
 */
export function validateSettingValue(spec, rawValue) {
  if (spec.kind === "switch") {
    return null;
  }
  const text = rawValue == null ? "" : String(rawValue).trim();
  const label = String(spec.label || spec.key);
  if (!text) {
    return spec.required ? `${label} is required.` : null;
  }
  if (spec.kind === "number") {
    const num = Number(text);
    if (!Number.isFinite(num)) {
      return `${label} must be a number.`;
    }
    if (spec.integer && !Number.isInteger(num)) {
      return `${label} must be a whole number.`;
    }
    if (spec.min !== undefined && num < spec.min) {
      return `${label} must be at least ${spec.min}.`;
    }
    if (spec.max !== undefined && num > spec.max) {
      return `${label} must be at most ${spec.max}.`;
    }
  }
  if (spec.kind === "text" && spec.pattern) {
    try {
      if (!new RegExp(`^(?:${spec.pattern})$`).test(text)) {
        return `${label} does not match the required format.`;
      }
    } catch { return `${label} has an invalid pattern.`; }
  }
  if (
    spec.kind === "choice" &&
    Array.isArray(spec.choices) &&
    !spec.choices.includes(text)
  ) {
    return `${label} must be one of the allowed choices.`;
  }
  return null;
}
