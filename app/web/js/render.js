/**
 * DOM rendering helpers for Camsplit Review's boundary, clip, and doctor panels.
 */

import {
  deleteBoundarySelection,
  hasPendingEdits,
  isSafeJpegDataUri,
  normalizeStatus,
  promoteRejectedSelection,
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
 * Render the clips table, boundary review cards, and rejected candidate cards.
 * @param {Record<string, any>} els
 * @param {any} state
 * @param {boolean} isBusy
 * @param {() => void} onChange
 */
export function renderReviewView(els, state, isBusy, onChange) {
  const { data } = state;
  els.summary.textContent = `${data.tape.name} (${data.tape.duration_clock}), ${data.clips.length} clips`;
  els.cutBar.classList.remove("hidden");
  els.clipsSection.classList.remove("hidden");
  els.boundariesSection.classList.remove("hidden");
  els.rejectedSection.classList.remove("hidden");
  els.applyEditsBtn.disabled = isBusy || !hasPendingEdits(state);

  els.clipsBody.replaceChildren();
  for (const clip of data.clips) {
    const tr = document.createElement("tr");
    const cells = [
      String(clip.index),
      clip.start_clock,
      clip.end_clock,
      clip.duration_clock,
      clip.flags.join(", ") || "-",
      clip.first_stamp || "-",
    ];
    for (const val of cells) {
      const td = document.createElement("td");
      td.textContent = val;
      tr.appendChild(td);
    }
    els.clipsBody.appendChild(tr);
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
    const actions = document.createElement("div");
    actions.className = "card-actions";
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.textContent = state.toggled.has(b.index) ? "Keep On" : "Toggle Off";
    toggleBtn.addEventListener("click", () => {
      toggleBoundarySelection(state, b.index);
      onChange();
    });
    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "danger";
    deleteBtn.textContent = state.deleted.has(b.index) ? "Undo Delete" : "Delete";
    deleteBtn.addEventListener("click", () => {
      deleteBoundarySelection(state, b.index);
      onChange();
    });
    actions.append(toggleBtn, deleteBtn);
    card.append(title, meta, thumbs, actions);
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
}

/**
 * Render preflight doctor check rows with inline Setup Models fix buttons.
 * @param {HTMLElement} listEl
 * @param {Array<Record<string, any>>} checks
 * @param {() => void} onSetupModels
 */
export function renderDoctorRows(listEl, checks, onSetupModels) {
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
    }
    listEl.appendChild(li);
  }
}
