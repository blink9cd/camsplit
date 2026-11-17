# Changelog

Notable changes to this project, newest first.

## 0.2.0 - 2026-11-17

### Added

- `categorize`, the stage after `cut`: `categorize --clips-dir <folder>`
  (repeated per tape) votes one camera date per clip from the stamp readings inside the
  clip's span of the tape, copies the clip into a new `work/categorized/run-NN` folder,
  under `by_year/` when the date is trusted or `undated/` when a flag is raised
  (`no-stamp`, `low-confidence`, `implausible`, `reset-clock`, `out-of-order`), and writes
  a text record beside each copy: the stamp's reading, any title overlay read from the
  clip's frames with `ffmpeg` and `tesseract`, and a local Whisper transcript from
  `whisper-cli`. It never overwrites, fingerprints every input before and after, records
  the run in `categorize.json`, prints one line per clip as it finishes, and exits 1 when
  a clip failed or an input changed. Its options are `--plan`, `--splits`, `--work`,
  `--min-confidence` (default 0.8), `--link`, `--no-transcript`, `--whisper-model`,
  `--vad-model`, and `--language` (default `en`). The transcript needs `whisper.cpp` and
  two model files that camsplit never downloads; `--no-transcript` needs neither, and
  `--help` prints the models folder's default path whole, spaces included. See
  *categorize* in `camsplit.md`, and `samples/README.md` for a hand run on the demo tape.
- `compare`, for choosing VHS cleanup filters by eye: it renders a `--seconds` excerpt
  (default 10, at most 120) from `--start` of one clip beside itself after each candidate
  filter, from `--variants` JSON or a built-in list of sixteen, times each filter against
  real time, and writes a side-by-side video, `--stills` stills (default 3),
  `compare.html`, and `compare.json` into a new `work/<slug>/compare` folder. The
  excerpt's `idet` interlacing verdict heads the page. A filter must be one linear chain
  of filters on an allowlist that takes no file path; a variant that fails, or changes
  the picture's size or frame count, is recorded `FAIL` and the run exits 1. A full disk
  or refused permission while one variant renders fails that variant only, and
  `compare.json` is still written.
- `compare --baseline`, one filter chain held to the variants' checks that the left side,
  the unfiltered stills, and every variant start from, so each page compares one step
  against the step before it. `compare.json` gains a `baseline` block.
- `compare --audio`, for choosing the audio cleanup by ear: it compares the clip's first
  audio stream instead of its picture, rendering the excerpt's sound unfiltered (after
  `--baseline`, if any) and after each audio variant to a 16-bit PCM WAV at the clip's
  own rate and channels, timing each against real time, and measuring its mean and peak
  level with `volumedetect`. `--variants` and `--baseline` then hold audio chains, held
  to a second allowlist that takes no file path (`loudnorm` only without its
  `stats_file`; `arnndn` and filters that change the sound's length refused); a picture
  filter under `--audio`, or the reverse, exits 2, and `--stills` is ignored. The
  built-in audio list has nine variants: a highpass, a 60 Hz hum notch, three `afftdn`
  strengths, `adeclick`, `adeclip`, `loudnorm`, and `dynaudnorm`; `anlmdn` is left out,
  since `ffmpeg` 9.0.2 faults in it. It writes `compare.html`, with an original and a
  filtered player per variant and each file's levels, `compare.json`, and `audio/` into
  the next free `compare` folder. A clip with no audio stream, an excerpt holding none, a
  run whose WAVs would pass 2 GiB, and a clip whose audio timestamps claim less sound
  than it decodes to each exit 2 and leave no empty compare folder. Every WAV is also
  capped as it is written, and a variant that reaches its cap, or ends more than 0.1 s
  from the original's length, fails; a full disk or refused permission while one variant
  renders fails that variant only. `compare.json` names its run's kind in a `mode` key,
  `picture` or `audio`, in both kinds of run. See *Comparing the sound* in
  `camsplit.md`, and `samples/README.md` for a hand run that ages the demo tape's sound.
- `clean`, the VHS cleanup stage: `clean --clips-dir <folder>` re-encodes
  every `.mp4` clip of a clips folder through one chain: `bwdif` deinterlacing when
  `idet` reads the clip interlaced (`--deinterlace {auto,on,off}`), the head-switching
  band masked black (`--band-lines`, default 8), the chroma shifted left
  (`--chroma-shift`, default 4), and a light `hqdn3d` (`--denoise {light,none}`). Video
  is encoded as `cut` encodes it (`--crf 18`, `--preset medium`) and audio is copied.
  The cleaned clips keep their names in a new `clean` folder beside the clips folder,
  each checked against its source's size, sound, and length before it is published, and
  `clean.json` records the settings and each clip's reading and status. A clip that fails
  is recorded with a one-line reason and the rest run; it exits 1 when any clip failed.

  A failure reason in `compare` or `clean` names files only: the clips, output, and
  parent folders are cut out of any `ffmpeg` or `ffprobe` text before a reason is
  recorded or printed, and printed names and reasons escape control characters, line
  separators, and lone surrogates. `categorize` holds its printed lines and text records
  to the same escaping, and a failed title or transcript read records neither a program's
  path nor a home-folder path. As `clean` does, `categorize` reads every clip as MP4, and
  `compare` every `.mp4`-named input, whatever the file holds, so a `.mp4` that is really
  an `ffconcat` script cannot pull in files the run was not given.

### Changed

- The README lists all nine commands, with the prerequisites of `categorize`, `compare`,
  and `clean`, and every command in `samples/` runs from the clone's root.
- Tests only: the frame scorer's bookkeeping is now measured by tests rather than
  excluded from coverage, with byte-identical scores on the demo tape, and the property
  tests load one deterministic Hypothesis profile.
