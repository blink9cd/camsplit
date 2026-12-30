/**
 * DOM rendering helpers for Camsplit Review's clips, boundaries, dropped spans, and doctor panels.
 */

import {
  deleteBoundarySelection,
  hasPendingEdits,
  isSafeJpegDataUri,
  normalizeStatus,
  parseTimestamp,
  promoteRejectedSelection,
  removeManualCut,
  setBoundaryEdit,
  setClipTrim,
  toggleBoundarySelection,
} from "./review_model.js";

/**
 * Build a figure element for a validated JPEG data URI or a placeholder note.
 * @param {unknown} src
 * @param {string} label
 * @returns {HTMLElement}
 */
export function thumbFigure(src, label) {
  const fig = document.createElement("figure");
  if (isSafeJpegDataUri(src)) {
    const img = document.createElement("img");
    img.src = /** @type {string} */ (src);
    img.alt = label;
    fig.appendChild(img);
  } else {
    const note = document.createElement("p");
    note.className = "dim";
    note.textContent = `no ${label} thumbnail`;
    fig.appendChild(note);
  }
  const cap = document.createElement("figcaption");
  cap.textContent = label;
  fig.appendChild(cap);
  return fig;
}

/**
 * Render one numeric trim input cell bound to `state.clipTrims`.
 * @param {any} state
 * @param {Record<string, any>} clip
 * @param {"trim_head" | "trim_tail"} field
 * @param {boolean} isBusy
 * @param {() => void} onChange
 * @returns {HTMLElement}
 */
function trimCell(state, clip, field, isBusy, onChange) {
  const td = document.createElement("td");
  const input = document.createElement("input");
  input.type = "number";
  input.step = "0.1";
  input.min = "0";
  input.className = "trim-input";
  input.disabled = isBusy;
  input.setAttribute("data-focus-key", `trim-${clip.index}-${field}`);
  const staged = state.clipTrims.get(clip.index);
  const current = staged ? staged[field] : clip[field] ?? 0;
  input.value = String(current);
  input.addEventListener("change", () => {
    const val = Number(input.value);
    if (!Number.isFinite(val) || val < 0) {
      input.value = String(current);
      return;
    }
    const existing = state.clipTrims.get(clip.index) || {
      trim_head: clip.trim_head ?? 0,
      trim_tail: clip.trim_tail ?? 0,
    };
    const nextHead = field === "trim_head" ? val : existing.trim_head;
    const nextTail = field === "trim_tail" ? val : existing.trim_tail;
    setClipTrim(state, clip.index, nextHead, nextTail);
    onChange();
  });
  td.appendChild(input);
  return td;
}

/**
 * Render the clips table, manual cuts, boundaries, rejected candidates, and dropped spans.
 * @param {Record<string, any>} els
 * @param {any} state
 * @param {boolean} isBusy
 * @param {() => void} onChange
 */
export function renderReviewView(els, state, isBusy, onChange) {
  const activeEl = typeof document !== "undefined" ? document.activeElement : null;
  const focusKey =
    activeEl && typeof activeEl.getAttribute === "function"
      ? activeEl.getAttribute("data-focus-key")
      : null;
  const { data } = state;
  els.summary.textContent = `${data.tape.name} (${data.tape.duration_clock}), ${data.clips.length} clips`;
  els.cutBar.classList.remove("hidden");
  els.clipsSection.classList.remove("hidden");
  els.boundariesSection.classList.remove("hidden");
  els.rejectedSection.classList.remove("hidden");
  if (els.droppedSection) {
    els.droppedSection.classList.remove("hidden");
  }
  els.applyEditsBtn.disabled = isBusy || !hasPendingEdits(state);

  els.clipsBody.replaceChildren();
  for (const clip of data.clips) {
    const tr = document.createElement("tr");
    const leading = [
      String(clip.index),
      clip.start_clock,
      clip.end_clock,
      clip.duration_clock,
    ];
    for (const val of leading) {
      const td = document.createElement("td");
      td.textContent = val;
      tr.appendChild(td);
    }
    tr.appendChild(trimCell(state, clip, "trim_head", isBusy, onChange));
    tr.appendChild(trimCell(state, clip, "trim_tail", isBusy, onChange));
    const trailing = [clip.flags.join(", ") || "-", clip.first_stamp || "-"];
    for (const val of trailing) {
      const td = document.createElement("td");
      td.textContent = val;
      tr.appendChild(td);
    }
    els.clipsBody.appendChild(tr);
  }

  if (els.manualCutsList) {
    els.manualCutsList.replaceChildren();
    for (const t of state.manualCuts) {
      const chip = document.createElement("span");
      chip.className = "badge badge-ok";
      chip.textContent = `New cut @ ${t}s `;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.textContent = "Remove";
      rm.disabled = isBusy;
      rm.addEventListener("click", () => {
        removeManualCut(state, t);
        onChange();
      });
      chip.appendChild(rm);
      els.manualCutsList.appendChild(chip);
    }
  }

  els.boundariesList.replaceChildren();
  for (const b of data.boundaries) {
    const card = document.createElement("article");
    card.className = "review-item";
    if (state.deleted.has(b.index)) {
      card.classList.add("marked-delete");
    } else if (state.toggled.has(b.index)) {
      card.classList.add("marked-toggle");
    }
    const title = document.createElement("strong");
    title.textContent = `Boundary ${b.index + 1}: ${b.start_clock} to ${b.end_clock}`;
    const meta = document.createElement("p");
    meta.className = "dim";
    meta.textContent = `${b.kind} (${b.confidence}): ${b.reason}`;
    const thumbs = document.createElement("div");
    thumbs.className = "thumbs";
    thumbs.append(
      thumbFigure(b.thumb_before, "before"),
      thumbFigure(b.thumb_after, "after"),
    );
    const editRow = document.createElement("div");
    editRow.className = "time-edit-row";
    const staged = state.boundaryEdits.get(b.index);
    const editDisabled = isBusy || state.deleted.has(b.index) || state.toggled.has(b.index);
    const startInput = document.createElement("input");
    startInput.type = "text";
    startInput.value = staged ? String(staged.start) : b.start_clock;
    startInput.disabled = editDisabled;
    startInput.setAttribute("aria-label", `Boundary ${b.index + 1} start`);
    startInput.setAttribute("data-focus-key", `boundary-${b.index}-start`);
    const endInput = document.createElement("input");
    endInput.type = "text";
    endInput.value = staged ? String(staged.end) : b.end_clock;
    endInput.disabled = editDisabled;
    endInput.setAttribute("aria-label", `Boundary ${b.index + 1} end`);
    endInput.setAttribute("data-focus-key", `boundary-${b.index}-end`);
    const errorNote = document.createElement("p");
    errorNote.className = "dim error hidden";
    errorNote.setAttribute("role", "alert");
    const applyTime = () => {
      const s = parseTimestamp(startInput.value);
      const e = parseTimestamp(endInput.value);
      if (s !== null && e !== null && s <= e) {
        errorNote.textContent = "";
        errorNote.classList.add("hidden");
        setBoundaryEdit(state, b.index, s, e);
        onChange();
      } else {
        const prev = state.boundaryEdits.get(b.index);
        startInput.value = prev ? String(prev.start) : b.start_clock;
        endInput.value = prev ? String(prev.end) : b.end_clock;
        errorNote.textContent = "Enter valid start <= end timestamps (seconds or HH:MM:SS.mmm).";
        errorNote.classList.remove("hidden");
      }
    };
    startInput.addEventListener("change", applyTime);
    endInput.addEventListener("change", applyTime);
    editRow.append(startInput, endInput);
    const actions = document.createElement("div");
    actions.className = "card-actions";
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.disabled = isBusy;
    toggleBtn.textContent = state.toggled.has(b.index) ? "Keep On" : "Toggle Off";
    toggleBtn.addEventListener("click", () => {
      toggleBoundarySelection(state, b.index);
      onChange();
    });
    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "danger";
    deleteBtn.disabled = isBusy;
    deleteBtn.textContent = state.deleted.has(b.index) ? "Undo Delete" : "Delete";
    deleteBtn.addEventListener("click", () => {
      deleteBoundarySelection(state, b.index);
      onChange();
    });
    actions.append(toggleBtn, deleteBtn);
    card.append(title, meta, thumbs, editRow, errorNote, actions);
    els.boundariesList.appendChild(card);
  }

  els.rejectedList.replaceChildren();
  for (const r of data.rejected) {
    const card = document.createElement("article");
    card.className = "review-item";
    if (state.promoted.has(r.index)) {
      card.classList.add("marked-promote");
    }
    const title = document.createElement("strong");
    title.textContent = `Rejected ${r.index + 1}: ${r.clock}`;
    const meta = document.createElement("p");
    meta.className = "dim";
    meta.textContent = r.reason;
    const thumbs = document.createElement("div");
    thumbs.className = "thumbs";
    thumbs.append(
      thumbFigure(r.thumb_before, "before"),
      thumbFigure(r.thumb_after, "after"),
    );
    const actions = document.createElement("div");
    actions.className = "card-actions";
    const promoteBtn = document.createElement("button");
    promoteBtn.type = "button";
    promoteBtn.disabled = isBusy;
    promoteBtn.textContent = state.promoted.has(r.index)
      ? "Undo Promote"
      : "Promote to Boundary";
    promoteBtn.addEventListener("click", () => {
      promoteRejectedSelection(state, r.index);
      onChange();
    });
    actions.append(promoteBtn);
    card.append(title, meta, thumbs, actions);
    els.rejectedList.appendChild(card);
  }

  if (els.droppedList) {
    els.droppedList.replaceChildren();
    const dropped = Array.isArray(data.dropped) ? data.dropped : [];
    for (const d of dropped) {
      const card = document.createElement("article");
      card.className = "review-item";
      const title = document.createElement("strong");
      title.textContent = `Dropped ${d.index + 1}: ${d.start_clock} to ${d.end_clock}`;
      const meta = document.createElement("p");
      meta.className = "dim";
      meta.textContent = d.reason;
      const thumbs = document.createElement("div");
      thumbs.className = "thumbs";
      thumbs.append(
        thumbFigure(d.thumb_start, "start"),
        thumbFigure(d.thumb_end, "end"),
      );
      card.append(title, meta, thumbs);
      els.droppedList.appendChild(card);
    }
  }
  if (focusKey && typeof document !== "undefined" && typeof document.querySelector === "function") {
    const next = /** @type {HTMLElement | null} */ (
      document.querySelector(`[data-focus-key="${focusKey}"]`)
    );
    if (next && typeof next.focus === "function") {
      next.focus();
    }
  }
}

/**
 * Render preflight doctor check rows with inline Setup Models and Open Settings buttons.
 * @param {HTMLElement} listEl
 * @param {Array<Record<string, any>>} checks
 * @param {() => void} onSetupModels
 * @param {(key: string) => void} [onOpenSetting]
 */
export function renderDoctorRows(listEl, checks, onSetupModels, onOpenSetting) {
  listEl.replaceChildren();
  for (const item of checks) {
    const status = normalizeStatus(item.status);
    const li = document.createElement("li");
    li.className = "check-row";
    const left = document.createElement("div");
    const badge = document.createElement("span");
    badge.className = `badge badge-${status}`;
    badge.textContent = status;
    const text = document.createElement("span");
    text.textContent = `${item.label}: ${item.detail}`;
    left.append(badge, text);
    li.appendChild(left);
    if (item.fix_action === "setup-models") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "Setup Models";
      btn.addEventListener("click", onSetupModels);
      li.appendChild(btn);
    } else if (
      typeof item.fix_action === "string" &&
      item.fix_action.startsWith("open-settings:") &&
      onOpenSetting
    ) {
      const key = item.fix_action.slice("open-settings:".length);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "Open Settings";
      btn.addEventListener("click", () => onOpenSetting(key));
      li.appendChild(btn);
    }
    listEl.appendChild(li);
  }
}
