/**
 * Left sidebar view (`RunList`) for the generic Dock Kit Web UI.
 *
 * Renders:
 * - Drag-and-drop dropzone + Add Files… / Add Folder… buttons matching `accepts`
 * - Running job card with determinate or indeterminate progress bar + Stop button
 * - Pending queue list with Remove buttons
 * - Finished history list with status badges, optional row cover thumbnails,
 *   selection highlight, Forget buttons, and Clear History button
 */

import { formatProgress, itemDisplayName, jobStatusKind } from "./state.js";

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
 * Build the drag-and-drop zone and Add Files / Add Folder buttons.
 * @param {any} doc
 * @param {Record<string, any> | null | undefined} accepts
 * @param {string | null | undefined} chooseLabel
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildDropzone(doc, accepts, chooseLabel, handlers) {
  const zone = el(doc, "section", "dropzone");
  zone.setAttribute("aria-label", "Drop files or folders to queue");

  const hint = el(
    doc,
    "p",
    "dropzone-hint",
    "Drop items here or choose from disk",
  );
  zone.appendChild(hint);

  zone.addEventListener("dragover", (evt) => {
    evt.preventDefault();
    zone.classList.add("is-dragover");
  });
  zone.addEventListener("dragleave", () => {
    zone.classList.remove("is-dragover");
  });
  zone.addEventListener("drop", (evt) => {
    evt.preventDefault();
    zone.classList.remove("is-dragover");
    const files = evt.dataTransfer?.files;
    if (files && files.length > 0) {
      handlers.onDropFiles(files);
    }
  });

  const actions = el(doc, "div", "dropzone-actions");
  const acceptsFolders = accepts?.folders === true;
  const extensions = Array.isArray(accepts?.extensions)
    ? accepts.extensions
    : [];
  const acceptsFiles = !acceptsFolders || extensions.length > 0;

  if (acceptsFiles) {
    const btnFiles = el(
      doc,
      "button",
      "btn btn-primary btn-add-files",
      chooseLabel || "Add Files…",
    );
    btnFiles.type = "button";
    btnFiles.addEventListener("click", () => handlers.onChooseFiles());
    actions.appendChild(btnFiles);
  }
  if (acceptsFolders) {
    const btnFolder = el(
      doc,
      "button",
      "btn btn-add-folder",
      "Add Folder…",
    );
    btnFolder.type = "button";
    btnFolder.addEventListener("click", () => handlers.onChooseFolder());
    actions.appendChild(btnFolder);
  }
  zone.appendChild(actions);
  return zone;
}

/**
 * Build the currently running job card.
 * @param {any} doc
 * @param {Record<string, any>} running
 * @param {string | null} selectedJobId
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildRunningCard(doc, running, selectedJobId, handlers) {
  const card = el(doc, "section", "running-card");
  card.setAttribute("aria-label", "Running job");
  if (running.job_id === selectedJobId) {
    card.classList.add("is-selected");
  }

  const head = el(doc, "div", "running-header");
  const titleBtn = el(
    doc,
    "button",
    "running-title-btn",
    itemDisplayName(running.item),
  );
  titleBtn.type = "button";
  titleBtn.addEventListener("click", () => handlers.onSelect(running.job_id));

  const stopBtn = el(doc, "button", "btn btn-danger btn-small btn-stop", "Stop");
  stopBtn.type = "button";
  stopBtn.addEventListener("click", (evt) => {
    evt.stopPropagation();
    handlers.onStop(running.job_id);
  });

  head.append(titleBtn, stopBtn);
  card.appendChild(head);

  const { pct, label } = formatProgress(running);
  const track = el(doc, "div", "progress-track");
  track.setAttribute("role", "progressbar");
  if (pct !== null) {
    track.setAttribute("aria-valuenow", String(pct));
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
  }
  const fill = el(
    doc,
    "div",
    pct === null ? "progress-fill is-indeterminate" : "progress-fill",
  );
  if (pct !== null) {
    fill.style.width = `${pct}%`;
  }
  track.appendChild(fill);

  const detail = el(doc, "p", "running-detail", label);
  card.append(track, detail);
  return card;
}

/**
 * Build the pending queue section.
 * @param {any} doc
 * @param {Record<string, any>[]} waiting
 * @param {string | null} selectedJobId
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildPendingSection(doc, waiting, selectedJobId, handlers) {
  const sec = el(doc, "section", "queue-section");
  sec.appendChild(el(doc, "h2", "section-heading", `Pending (${waiting.length})`));
  const list = el(doc, "ul", "job-list pending-list");

  for (const job of waiting) {
    const li = el(doc, "li", "job-row pending-row");
    if (job.job_id === selectedJobId) {
      li.classList.add("is-selected");
    }
    const selectBtn = el(doc, "button", "job-row-main");
    selectBtn.type = "button";
    selectBtn.addEventListener("click", () => handlers.onSelect(job.job_id));
    selectBtn.append(
      el(doc, "span", "job-name", itemDisplayName(job.item)),
      el(doc, "span", "badge badge-pending", String(job.action || "run")),
    );

    const removeBtn = el(
      doc,
      "button",
      "btn btn-small btn-remove",
      "Remove",
    );
    removeBtn.type = "button";
    removeBtn.addEventListener("click", (evt) => {
      evt.stopPropagation();
      handlers.onRemove(job.job_id);
    });

    li.append(selectBtn, removeBtn);
    list.appendChild(li);
  }
  sec.appendChild(list);
  return sec;
}

/**
 * Build the finished history section.
 * @param {any} doc
 * @param {Record<string, any>[]} history
 * @param {Record<string, any>} model
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildHistorySection(doc, history, model, handlers) {
  const sec = el(doc, "section", "history-section");
  const head = el(doc, "div", "section-header");
  head.appendChild(el(doc, "h2", "section-heading", `History (${history.length})`));
  if (history.length > 0) {
    const clearBtn = el(
      doc,
      "button",
      "btn btn-small btn-clear-history",
      "Clear History",
    );
    clearBtn.type = "button";
    clearBtn.addEventListener("click", () => handlers.onClearHistory());
    head.appendChild(clearBtn);
  }
  sec.appendChild(head);

  if (history.length === 0) {
    sec.appendChild(el(doc, "p", "empty-hint", "No completed jobs yet."));
    return sec;
  }

  const list = el(doc, "ul", "job-list history-list");
  const showThumb = model.coverSpec?.row_thumbnail === true;
  const thumbs = model.rowThumbnails || {};

  for (const job of history) {
    const status = jobStatusKind(job);
    const li = el(doc, "li", "job-row history-row");
    if (job.job_id === model.selectedJobId) {
      li.classList.add("is-selected");
    }

    const selectBtn = el(doc, "button", "job-row-main");
    selectBtn.type = "button";
    if (job.job_id === model.selectedJobId) {
      selectBtn.setAttribute("aria-current", "true");
    }
    selectBtn.addEventListener("click", () => handlers.onSelect(job.job_id));

    if (showThumb && thumbs[job.job_id]) {
      const img = el(doc, "img", "row-thumb");
      img.src = thumbs[job.job_id];
      img.alt = "";
      selectBtn.appendChild(img);
    }

    const meta = el(doc, "span", "job-row-text");
    const topLine = el(doc, "span", "job-row-top");
    topLine.append(
      el(doc, "span", "job-name", itemDisplayName(job.item)),
      el(doc, "span", `badge badge-${status}`, status),
    );
    meta.appendChild(topLine);
    if (job.summary) {
      meta.appendChild(el(doc, "span", "job-summary", String(job.summary)));
    }
    selectBtn.appendChild(meta);

    const forgetBtn = el(
      doc,
      "button",
      "btn btn-small btn-forget",
      "Forget",
    );
    forgetBtn.type = "button";
    forgetBtn.addEventListener("click", (evt) => {
      evt.stopPropagation();
      handlers.onForget(job.job_id);
    });

    li.append(selectBtn, forgetBtn);
    list.appendChild(li);
  }
  sec.appendChild(list);
  return sec;
}

/**
 * Render the complete RunList sidebar into `container`.
 * @param {any} container
 * @param {Record<string, any>} model
 * @param {Record<string, any>} handlers
 * @param {any} [doc]
 */
export function renderRunList(container, model, handlers, doc) {
  /** @type {any[]} */
  const children = [
    buildDropzone(doc, model.accepts, model.chooseLabel, handlers),
  ];
  if (model.running) {
    children.push(
      buildRunningCard(doc, model.running, model.selectedJobId, handlers),
    );
  }
  const waiting = Array.isArray(model.waiting) ? model.waiting : [];
  if (waiting.length > 0) {
    children.push(
      buildPendingSection(doc, waiting, model.selectedJobId, handlers),
    );
  }
  const history = Array.isArray(model.history) ? model.history : [];
  children.push(buildHistorySection(doc, history, model, handlers));
  container.replaceChildren(...children);
}
