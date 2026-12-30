# Compile dated clips into day and year videos

A hand run of `compile` that carries on from `README.md` beside this file: run that first,
in the same shell, so `PY` and `DEMO` are set and `categorize` has written
`$DEMO/work/categorized/run-01`. It needs `ffmpeg` (built with `libx264` and `aac`) and
`ffprobe` on `PATH`.

Merge the dated demo clips into chronological day and year MP4 compilations (the default
`--group day+year`), with a 2-second date title card on each day change and embedded MP4
chapter markers:

```bash
"$PY" camsplit.py compile --categorized-dir "$DEMO/work/categorized/run-01"
```

It writes the compilations under `$DEMO/work/categorized/run-01/compilations/` and exits
0:

```text
by_day/1997/1997-06-14.mp4
by_day/2001/2001-12-12.mp4
by_day/2002/2002-09-02.mp4
by_year/1997.mp4
by_year/2001.mp4
by_year/2002.mp4
compile.json
```

Pass `--group month` or `--group all` to also build monthly compilations under
`by_month/<YYYY>/`, `--overlay corner-date` to burn a 3-second corner date instead of a
title card, or `--year 1997` to compile a single year.
