import assert from "node:assert/strict";
import test from "node:test";

import {
  buildCompileRequest,
  buildRecategorizeRequest,
  clipStreamUrl,
  createLibraryState,
  filterLibraryClips,
  formatCompileSummary,
  stageDateOverride,
  stageYearShift,
} from "../js/library.js";

const SAMPLE_LIBRARY = {
  categorized_dir: "/work/categorized/run-01",
  clean_names: true,
  separate_notes: true,
  years: ["1986", "1994"],
  flag_counts: { "reset-clock": 1, "no-stamp": 1 },
  clips: [
    {
      key: "tape_clip01.mp4",
      tag: "T3-1 c01",
      tape: "3_51890146_unmarked_cases_2_1_video",
      index: 1,
      relpath: "by_year/1986/1986-11-09 - Kids playing (T3-1 c01).mp4",
      filename: "1986-11-09 - Kids playing (T3-1 c01).mp4",
      year: "1986",
      day: "1986-11-09",
      time: "14:20",
      flags: [],
      override: false,
      summary: "Kids playing",
      scene: "Kids playing in the backyard",
      title_text: "",
      duration: 12.5,
    },
    {
      key: "tape_clip02.mp4",
      tag: "T3-1 c02",
      tape: "3_51890146_unmarked_cases_2_1_video",
      index: 2,
      relpath: "undated/T3-1 c02 - Opening gifts.mp4",
      filename: "T3-1 c02 - Opening gifts.mp4",
      year: null,
      day: "1986-01-01",
      time: "00:05",
      flags: ["reset-clock"],
      override: false,
      summary: "Opening gifts",
      scene: "Opening gifts by the tree",
      title_text: "WINTER",
      duration: 15.0,
    },
    {
      key: "tape_clip03.mp4",
      tag: "T3-1 c03",
      tape: "3_51890146_unmarked_cases_2_1_video",
      index: 3,
      relpath: "undated/T3-1 c03 - Summer trip.mp4",
      filename: "T3-1 c03 - Summer trip.mp4",
      year: null,
      day: null,
      time: null,
      flags: ["no-stamp"],
      override: false,
      summary: "Summer trip",
      scene: "",
      title_text: "SUMMER TRIP",
      duration: 20.0,
    },
  ],
};

test("filterLibraryClips filters by year, undated, flag, and search query", () => {
  const state = createLibraryState(SAMPLE_LIBRARY);
  assert.equal(filterLibraryClips(state.clips, { year: "all", flag: "all", query: "" }).length, 3);
  assert.equal(
    filterLibraryClips(state.clips, { year: "1986", flag: "all", query: "" }).length,
    1,
  );
  assert.equal(
    filterLibraryClips(state.clips, { year: "undated", flag: "all", query: "" }).length,
    2,
  );
  assert.equal(
    filterLibraryClips(state.clips, { year: "all", flag: "reset-clock", query: "" })[0].tag,
    "T3-1 c02",
  );
  assert.equal(
    filterLibraryClips(state.clips, { year: "all", flag: "all", query: "summer" })[0].key,
    "tape_clip03.mp4",
  );
});

test("stageDateOverride and stageYearShift build recategorize request cleanly", () => {
  const state = createLibraryState(SAMPLE_LIBRARY);
  const res1 = stageDateOverride(state, ["tape_clip03.mp4"], {
    day: "1995-07-04",
    time: "10:30",
    undated: false,
  });
  assert.equal(res1.ok, true);

  const res2 = stageDateOverride(state, ["tape_clip02.mp4"], {
    day: "",
    time: "",
    undated: true,
  });
  assert.equal(res2.ok, true);

  const shiftRes = stageYearShift(state, ["tape_clip01.mp4"], 8);
  assert.equal(shiftRes.ok, true);

  const req = buildRecategorizeRequest(state);
  assert.equal(req.categorized_dir, "/work/categorized/run-01");
  assert.deepEqual(req.overrides["tape_clip03.mp4"], { day: "1995-07-04", time: "10:30" });
  assert.deepEqual(req.overrides["tape_clip02.mp4"], { undated: true });
  assert.deepEqual(req.shifts, ["T3-1 c01:+8"]);
});

test("stageDateOverride and stageYearShift validate inputs", () => {
  const state = createLibraryState(SAMPLE_LIBRARY);
  assert.equal(
    stageDateOverride(state, [], { day: "1995-07-04", time: "", undated: false }).ok,
    false,
  );
  assert.equal(
    stageDateOverride(state, ["tape_clip01.mp4"], { day: "bad", time: "", undated: false }).ok,
    false,
  );
  assert.equal(
    stageDateOverride(state, ["tape_clip01.mp4"], { day: "1995-07-04", time: "99:99", undated: false })
      .ok,
    false,
  );
  assert.equal(stageYearShift(state, ["tape_clip01.mp4"], 0).ok, false);
  assert.equal(stageYearShift(state, [], 5).ok, false);
});

test("clipStreamUrl builds loopback token URL or null in native mode", () => {
  const clip = SAMPLE_LIBRARY.clips[0];
  const loopbackUrl = clipStreamUrl(clip, {
    reviewToken: "tok123",
    categorizedDir: "/work/categorized/run-01",
  });
  assert.equal(
    loopbackUrl,
    `/api/clip?path=${encodeURIComponent(clip.relpath)}&token=tok123`,
  );
  const nativeUrl = clipStreamUrl(clip, {
    reviewToken: null,
    categorizedDir: "/work/categorized/run-01",
  });
  assert.equal(nativeUrl, null);
});

test("buildCompileRequest validates groups and constructs compile-library payload", () => {
  const state = createLibraryState(SAMPLE_LIBRARY);
  const ok = buildCompileRequest(state, {
    day: true,
    month: false,
    year: true,
    overlay: "date-card",
    yearFilter: "1994",
  });
  assert.equal(ok.ok, true);
  assert.deepEqual(ok.request, {
    categorized_dir: "/work/categorized/run-01",
    groups: ["day", "year"],
    overlay: "date-card",
    chapters: true,
    year: "1994",
  });

  const allGroups = buildCompileRequest(state, {
    day: true,
    month: true,
    year: true,
    overlay: "none",
    yearFilter: "",
  });
  assert.equal(allGroups.ok, true);
  assert.deepEqual(allGroups.request?.groups, ["day", "month", "year"]);
  assert.equal(allGroups.request?.year, "");

  const noneSelected = buildCompileRequest(state, {
    day: false,
    month: false,
    year: false,
    overlay: "corner-date",
    yearFilter: "",
  });
  assert.equal(noneSelected.ok, false);
});

test("formatCompileSummary summarizes counts, output folder, and unit errors", () => {
  const ok = formatCompileSummary({
    ok: true,
    out_dir: "/work/categorized/run-01/compilations",
    passed: 3,
    failed: 0,
    skipped_undated: 1,
    units: [],
  });
  assert.match(ok.text, /3 passed/);
  assert.match(ok.text, /0 failed/);
  assert.match(ok.text, /1 undated skipped/);
  assert.match(ok.text, /compilations/);
  assert.deepEqual(ok.errors, []);

  const partial = formatCompileSummary({
    ok: false,
    out_dir: "/work/categorized/run-01/compilations",
    passed: 1,
    failed: 1,
    skipped_undated: 0,
    units: [
      { kind: "day", key: "1986-11-09", status: "ok", error: null },
      { kind: "year", key: "1986", status: "failed", error: "ffmpeg exited 1" },
    ],
  });
  assert.deepEqual(partial.errors, ["year 1986: ffmpeg exited 1"]);
});
