/**
 * Right detail pane (`RunPane`) for the generic Dock Kit Web UI.
 *
 * Renders the selected job header, summary, Reveal in Explorer, offered follow-up
 * action buttons, and conditional sections (`cover`, `callouts`, `media`, `tracks`,
 * and `pictures`) only when present in the manifest and loaded record.
 */

import {
  extractCallouts,
  extractTracksView,
  filterOfferedActions,
  itemDisplayName,
  jobStatusKind,
} from "./state.js";

/**
 * Create an element with optional className and textContent.
 * @param {any} doc
 * @param {string} tag
 * @param {string} [className]
 * @param {string} [text]
 * @returns {any}
 */
function el(doc, tag, className = "", text = "") {
  const node = doc.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text) {
    node.textContent = text;
  }
  return node;
}

/**
 * Compute a concise human-readable duration between ISO timestamps, or empty string.
 * @param {string | null | undefined} started
 * @param {string | null | undefined} ended
 * @returns {string}
 */
function formatDuration(started, ended) {
  if (!started || !ended) {
    return "";
  }
  const ms = Date.parse(ended) - Date.parse(started);
  if (!Number.isFinite(ms) || ms < 0) {
    return "";
  }
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) {
    return `${seconds}s`;
  }
  const mins = Math.floor(seconds / 60);
  const rem = seconds % 60;
  return `${mins}m ${rem}s`;
}

/**
 * Render the cover art preview section with optional squareness badge.
 * @param {any} doc
 * @param {Record<string, any>} coverPreview
 * @param {Record<string, any> | null | undefined} coverSpec
 * @returns {any}
 */
function buildCoverSection(doc, coverPreview, coverSpec) {
  const sec = el(doc, "section", "pane-section cover-section");
  sec.appendChild(el(doc, "h3", "pane-heading", "Cover"));
  const wrap = el(doc, "div", "cover-card");
  const img = el(doc, "img", "cover-img");
  img.src = coverPreview.data_url;
  img.alt = "Item cover preview";
  wrap.appendChild(img);

  const info = el(doc, "div", "cover-meta");
  if (coverPreview.width && coverPreview.height) {
    info.appendChild(
      el(
        doc,
        "span",
        "cover-dims",
        `${coverPreview.width} × ${coverPreview.height}`,
      ),
    );
  }
  if (coverSpec?.show_squareness === true && typeof coverPreview.square === "boolean") {
    info.appendChild(
      el(
        doc,
        "span",
        coverPreview.square
          ? "badge badge-ok square-badge"
          : "badge badge-review square-badge",
        coverPreview.square ? "Square" : "Not square",
      ),
    );
  }
  wrap.appendChild(info);
  sec.appendChild(wrap);
  return sec;
}

/**
 * Render callouts with optional action trigger buttons.
 * @param {any} doc
 * @param {Array<{ tone: string, text: string, action: string | null }>} callouts
 * @param {Map<string, Record<string, any>>} offeredByName
 * @param {Record<string, any>} job
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildCalloutsSection(doc, callouts, offeredByName, job, handlers) {
  const sec = el(doc, "section", "pane-section callouts-section");
  sec.appendChild(el(doc, "h3", "pane-heading", "Notes"));
  const list = el(doc, "ul", "callout-list");
  for (const callout of callouts) {
    const li = el(doc, "li", `callout-item callout-${callout.tone}`);
    li.appendChild(el(doc, "span", "callout-text", callout.text));
    const actionObj = callout.action ? offeredByName.get(callout.action) : null;
    if (actionObj) {
      const btn = el(doc, "button", "btn btn-small", String(actionObj.label));
      btn.type = "button";
      btn.addEventListener("click", () => handlers.onRunAction(actionObj, job));
      li.appendChild(btn);
    }
    list.appendChild(li);
  }
  sec.appendChild(list);
  return sec;
}

/**
 * Append a media preview image and optional dimensions to `container`.
 * @param {any} doc
 * @param {any} container
 * @param {Record<string, any>} side
 * @param {string} altText
 */
function appendMediaPreview(doc, container, side, altText) {
  const img = el(doc, "img", "media-img");
  img.src = side.data_url;
  img.alt = altText;
  container.appendChild(img);
  if (side.width && side.height) {
    container.appendChild(
      el(doc, "div", "muted-note", `${side.width} × ${side.height}`),
    );
  }
}

/**
 * Render the before/after media comparison table.
 * @param {any} doc
 * @param {Record<string, any>} mediaPreviews
 * @param {Record<string, any> | null | undefined} mediaSpec
 * @returns {any}
 */
function buildMediaSection(doc, mediaPreviews, mediaSpec) {
  const sec = el(doc, "section", "pane-section media-section");
  sec.appendChild(el(doc, "h3", "pane-heading", "Media Comparison"));
  const before = mediaPreviews.before;
  const after = mediaPreviews.after;

  if (
    before?.data_url &&
    before.data_url === after?.data_url &&
    mediaSpec?.unchanged_label
  ) {
    const label = String(mediaSpec.unchanged_label);
    const fig = el(doc, "figure", "media-unchanged");
    fig.appendChild(el(doc, "figcaption", "muted-note", label));
    appendMediaPreview(doc, fig, before, label);
    sec.appendChild(fig);
    return sec;
  }

  const table = el(doc, "table", "media-table");
  const thead = el(doc, "thead");
  const headRow = el(doc, "tr");
  headRow.append(
    el(doc, "th", "", String(mediaSpec?.before_label || "Before")),
    el(doc, "th", "", String(mediaSpec?.after_label || "After")),
  );
  thead.appendChild(headRow);

  const tbody = el(doc, "tbody");
  const bodyRow = el(doc, "tr");
  for (const side of [before, after]) {
    const td = el(doc, "td", "media-cell");
    if (side?.data_url) {
      appendMediaPreview(doc, td, side, "Media preview");
    } else {
      td.appendChild(el(doc, "span", "muted-note", "None"));
    }
    bodyRow.appendChild(td);
  }
  tbody.appendChild(bodyRow);
  table.append(thead, tbody);
  sec.appendChild(table);
  return sec;
}

/**
 * Render the tracks detail table (`overrides`, `reasons`, `notes`, `changes`, `run_notes`).
 * @param {any} doc
 * @param {{ detailHeaders: string[], rows: Record<string, any>[], runNotes: string[], runErrors: string[] }} tracksView
 * @returns {any}
 */
function buildTracksSection(doc, tracksView) {
  const sec = el(doc, "section", "pane-section tracks-section");
  sec.appendChild(el(doc, "h3", "pane-heading", `Items (${tracksView.rows.length})`));

  for (const note of tracksView.runNotes) {
    sec.appendChild(el(doc, "p", "run-note", note));
  }
  for (const err of tracksView.runErrors) {
    sec.appendChild(el(doc, "p", "run-error", err));
  }

  const table = el(doc, "table", "tracks-table");
  const thead = el(doc, "thead");
  const hr = el(doc, "tr");
  hr.append(el(doc, "th", "", "Item"), el(doc, "th", "", "Outcome"));
  for (const title of tracksView.detailHeaders) {
    hr.appendChild(el(doc, "th", "", title));
  }
  hr.appendChild(el(doc, "th", "", "Details"));
  thead.appendChild(hr);

  const tbody = el(doc, "tbody");
  for (const row of tracksView.rows) {
    const tr = el(doc, "tr", `track-row tone-${row.tone}`);
    tr.append(
      el(doc, "td", "track-name", itemDisplayName(row.name)),
      el(doc, "td", "track-outcome", row.outcome),
    );
    for (const val of row.detailValues) {
      tr.appendChild(el(doc, "td", "", val));
    }
    const details = [
      ...row.reasons,
      ...(row.note ? [row.note] : []),
      ...row.changes,
    ].join(" · ");
    tr.appendChild(el(doc, "td", "track-details", details));
    tbody.appendChild(tr);
  }
  table.append(thead, tbody);
  sec.appendChild(table);
  return sec;
}

/**
 * Render the pictures thumbnail strip with optional per-picture action buttons.
 * @param {any} doc
 * @param {Record<string, any>[]} pictures
 * @param {Map<string, Record<string, any>>} actionsByName
 * @param {Record<string, any>} job
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildPicturesSection(doc, pictures, actionsByName, job, handlers) {
  const sec = el(doc, "section", "pane-section pictures-section");
  sec.appendChild(el(doc, "h3", "pane-heading", "Previews"));
  const strip = el(doc, "div", "pictures-strip");
  for (const pic of pictures) {
    const fig = el(doc, "figure", "picture-card");
    const img = el(doc, "img", "picture-img");
    img.src = pic.data_url;
    img.alt = String(pic.label || "Preview");
    fig.appendChild(img);
    fig.appendChild(el(doc, "figcaption", "picture-label", String(pic.label || "")));
    const actionObj = pic.action ? actionsByName.get(pic.action) : null;
    if (actionObj) {
      const btn = el(doc, "button", "btn btn-small", String(actionObj.label));
      btn.type = "button";
      btn.addEventListener("click", () => handlers.onRunAction(actionObj, job));
      fig.appendChild(btn);
    }
    strip.appendChild(fig);
  }
  sec.appendChild(strip);
  return sec;
}

/**
 * Render the selected job detail pane into `container`.
 * @param {any} container
 * @param {Record<string, any>} model
 * @param {Record<string, any>} handlers
 * @param {any} [doc]
 */
export function renderRunPane(container, model, handlers, doc) {
  const job = model.job;
  if (!job) {
    const empty = el(doc, "div", "empty-pane");
    empty.append(
      el(doc, "h2", "empty-title", "No job selected"),
      el(
        doc,
        "p",
        "empty-hint",
        "Drop files or folders on the left, or select a run to inspect its details.",
      ),
    );
    container.replaceChildren(empty);
    return;
  }

  const actions = Array.isArray(model.manifest?.actions)
    ? model.manifest.actions
    : [];
  const actionsByName = new Map(actions.map((a) => [a.name, a]));
  const actionSpec = actionsByName.get(job.action || "run") || null;
  const status = jobStatusKind(job, model.runningId, model.pendingIds);

  const header = el(doc, "header", "pane-header");
  const titleWrap = el(doc, "div", "pane-title-wrap");
  titleWrap.append(
    el(doc, "h2", "pane-title", itemDisplayName(job.item)),
    el(doc, "span", `badge badge-${status}`, status),
  );
  header.appendChild(titleWrap);

  const metaParts = [];
  if (job.started) {
    metaParts.push(String(job.started));
  }
  const duration = formatDuration(job.started, job.ended);
  if (duration) {
    metaParts.push(duration);
  }
  if (metaParts.length > 0) {
    header.appendChild(el(doc, "p", "pane-meta", metaParts.join(" · ")));
  }
  if (job.summary) {
    header.appendChild(el(doc, "p", "pane-summary", String(job.summary)));
  }

  const toolbar = el(doc, "div", "pane-actions");
  if (job.item) {
    const revealBtn = el(
      doc,
      "button",
      "btn btn-reveal",
      "Reveal in Explorer",
    );
    revealBtn.type = "button";
    revealBtn.addEventListener("click", () => handlers.onReveal(job.item));
    toolbar.appendChild(revealBtn);
  }

  const offered = filterOfferedActions(actions, job, model.selectedRecord || null);
  const offeredByName = new Map(offered.map((a) => [a.name, a]));
  for (const act of offered) {
    const label =
      act.name === "run" && act.again_label ? act.again_label : act.label;
    const btn = el(doc, "button", "btn btn-action", String(label));
    btn.type = "button";
    btn.addEventListener("click", () => handlers.onRunAction(act, job));
    toolbar.appendChild(btn);
  }
  header.appendChild(toolbar);

  /** @type {any[]} */
  const sections = [header];

  if (model.coverPreview?.data_url) {
    sections.push(
      buildCoverSection(doc, model.coverPreview, model.manifest?.app?.cover),
    );
  }

  const callouts = extractCallouts(actionSpec, job, model.selectedRecord || null);
  if (callouts.length > 0) {
    sections.push(
      buildCalloutsSection(doc, callouts, offeredByName, job, handlers),
    );
  }

  if (model.mediaPreviews) {
    const mediaSpec = actionSpec?.media || model.manifest?.app?.media || null;
    sections.push(buildMediaSection(doc, model.mediaPreviews, mediaSpec));
  }

  const tracksSpec = actionSpec?.tracks || model.manifest?.app?.tracks || null;
  const tracksView = extractTracksView(tracksSpec, model.selectedRecord);
  if (tracksView && tracksView.rows.length > 0) {
    sections.push(buildTracksSection(doc, tracksView));
  }

  const pictures = Array.isArray(model.picturePreviews)
    ? model.picturePreviews
    : [];
  if (pictures.length > 0) {
    sections.push(
      buildPicturesSection(doc, pictures, actionsByName, job, handlers),
    );
  }

  container.replaceChildren(...sections);
}
