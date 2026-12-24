import assert from "node:assert/strict";
import test from "node:test";

import {
  buildEditPayload,
  createReviewState,
  isSafeJpegDataUri,
  normalizeStatus,
  parseCrf,
  summarizeDoctorChecks,
  toggleBoundarySelection,
  deleteBoundarySelection,
  promoteRejectedSelection,
} from "../js/review_model.js";

test("toggle, delete, and promote update pending edits without conflict", () => {
  const state = createReviewState({
    run_dir: "/tmp/run-01",
    slug: "holiday",
    boundaries: [
      { index: 0, start: 10, end: 10, kind: "cut", confidence: "high", reason: "cut" },
      { index: 1, start: 20, end: 22, kind: "gap", confidence: "high", reason: "gap" },
    ],
    rejected: [{ index: 0, t: 15, reason: "low score" }],
    clips: [],
  });

  toggleBoundarySelection(state, 0);
  assert.deepEqual([...state.toggled], [0]);

  // Deleting a toggled boundary moves it cleanly to deleted only.
  deleteBoundarySelection(state, 0);
  assert.deepEqual([...state.toggled], []);
  assert.deepEqual([...state.deleted], [0]);

  promoteRejectedSelection(state, 0);
  assert.deepEqual([...state.promoted], [0]);

  const payload = buildEditPayload(state);
  assert.deepEqual(payload, {
    run_dir: "/tmp/run-01",
    delete_indices: [0],
    toggle_indices: [],
    promote_indices: [0],
  });
});

test("summarizeDoctorChecks counts ok, warn, fail, and identifies fixable checks", () => {
  const summary = summarizeDoctorChecks([
    { id: "bin-ffmpeg", label: "ffmpeg", status: "ok", detail: "/bin/ffmpeg", fix_action: null },
    { id: "whisper-model", label: "Whisper model", status: "warn", detail: "missing", fix_action: "setup-models" },
    { id: "work", label: "Work folder", status: "fail", detail: "missing", fix_action: null },
  ]);
  assert.equal(summary.ok, 1);
  assert.equal(summary.warn, 1);
  assert.equal(summary.fail, 1);
  assert.equal(summary.hasSetupModelsFix, true);
});

test("parseCrf rejects blank and out-of-range values", () => {
  assert.equal(parseCrf("18"), 18);
  assert.equal(parseCrf("0"), 0);
  assert.equal(parseCrf("51"), 51);
  assert.equal(parseCrf(""), null);
  assert.equal(parseCrf("   "), null);
  assert.equal(parseCrf("18.5"), null);
  assert.equal(parseCrf("52"), null);
  assert.equal(parseCrf("-1"), null);
});

test("isSafeJpegDataUri and normalizeStatus enforce strict allowlists", () => {
  assert.equal(isSafeJpegDataUri("data:image/jpeg;base64,/9j/4AAQ"), true);
  assert.equal(isSafeJpegDataUri("javascript:alert(1)"), false);
  assert.equal(isSafeJpegDataUri(null), false);
  assert.equal(normalizeStatus("ok"), "ok");
  assert.equal(normalizeStatus("warn"), "warn");
  assert.equal(normalizeStatus("fail"), "fail");
  assert.equal(normalizeStatus("injected class"), "fail");
});
