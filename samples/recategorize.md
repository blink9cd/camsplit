# Re-date categorized clips

A hand run of `recategorize` that carries on from `README.md` beside this file: run that
first, in the same shell, so `PY` and `DEMO` are set and `categorize` has written
`$DEMO/work/categorized/run-01`. It needs no `ffmpeg`, `tesseract`, Whisper, or Ollama.

Preview shifting every `demo` clip's date forward by one year without moving any file:

```bash
"$PY" camsplit.py recategorize --categorized-dir "$DEMO/work/categorized/run-01" --shift "demo:+1" --dry-run
```

It prints each planned `old -> new` move (from `1997`, `2001`, and `2002` into `1998`,
`2002`, and `2003`) and exits 0 without changing disk files.

Apply the shift into a new folder so the original `run-01` stays untouched (omit
`--out-dir` to update in place with an atomic backup of `categorize.json`):

```bash
"$PY" camsplit.py recategorize --categorized-dir "$DEMO/work/categorized/run-01" --shift "demo:+1" --out-dir "$DEMO/work/categorized/run-01-shifted"
```

Open `$DEMO/work/categorized/run-01-shifted/by_year/2002/2002-12-12_1925_demo_clip03.txt`:
its `Camera date:` header reflects the shifted date while `Title text:`, `Scene:`, and
`Transcript:` are preserved verbatim, and `categorize.json` records the updated paths.
