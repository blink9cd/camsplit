# Clean the demo clips

A hand run of `clean` that anyone can repeat with no footage of their own. It carries on
from the run in `README.md` beside this file: run that first, in the same shell, so
`PY` and `DEMO` are set and `split` has cut the demo tape into
`$DEMO/work/demo/run-01/clips`. It needs `ffmpeg` (built with `libx264` and the `aac`
encoder) and `ffprobe`
on `PATH`.

The demo clips are clean, so first age a copy of each the way a worn VHS tape looks,
with the same filter `README.md` ages the tape with: grain in every plane, the color
planes shifted right, and a gray head-switching band along the bottom. The sound is
copied as it is. The copies go into a clips folder of their own, under the work folder:

```bash
mkdir -p "$DEMO/work/demo_aged/run-01/clips"
```

```bash
for clip in "$DEMO"/work/demo/run-01/clips/*.mp4; do ffmpeg -v error -nostdin -n -i "$clip" -vf "noise=c0s=12:c0f=t+u:c1s=24:c1f=t+u:c2s=24:c2f=t+u,chromashift=cbh=3:crh=3,drawbox=x=0:y=ih-ih/60:w=iw:h=ih/60:color=gray:t=fill" -c:v libx264 -crf 18 -pix_fmt yuv420p -c:a copy "$DEMO/work/demo_aged/run-01/clips/$(basename "$clip")"; done
```

Then clean them with the default chain:

```bash
"$PY" camsplit.py clean --clips-dir "$DEMO/work/demo_aged/run-01/clips"
```

It prints one line per clip, then the folder, and exits 0, in a minute or two:

```text
OK demo_clip01.mp4 (not deinterlaced: idet read it undetermined)
OK demo_clip02.mp4 (not deinterlaced: idet read it undetermined)
OK demo_clip03.mp4 (not deinterlaced: idet read it undetermined)
OK demo_clip04.mp4 (not deinterlaced: idet read it undetermined)
-> $DEMO/work/demo_aged/run-01/clean
```

The demo tape is progressive, and the grain leaves `idet` unable to call most frames
either way, so `$DEMO/work/demo_aged/run-01/clean/clean.json` records each clip's
verdict as `undetermined` and its deinterlace choice as not applied, with the reason.
Its `filter` is the rest of the default chain:
`drawbox=x=0:y=ih-12:w=iw:h=12:color=black:t=fill,chromashift=cbh=-4:crh=-4,hqdn3d=2:1.5:3:2.25`.

Open an aged clip and its cleaned copy side by side. In the cleaned one the gray band
is black, the color sits one pixel left of where it started (the copy was shifted right
by 3, the chain shifts left by 4), and the grain is lighter. Each cleaned clip has its
source's size and length, and every audio stream went through the chosen audio chain
(`aresample=async=1:first_pts=0,highpass=f=80,adeclip=w=15:o=50,afftdn=nr=16:nf=-30:tn=1,dynaudnorm=p=0.80:m=6:s=12,alimiter=limit=0.89:level=disabled`)
into AAC at 192k. A second
`clean` of the same folder writes `clean-2` beside the first. With `--deinterlace on`
each clip runs through `bwdif` too, in the field order idet's counts lean to; the grain
leaves idet calling no frame of the demo clips either field order, so the counts tie
and each line reads `bwdif tff, by default: idet's counts tie`.

Clean them again with `--no-audio`, which copies every audio stream unchanged packet for
packet rather than filtering it:

```bash
"$PY" camsplit.py clean --clips-dir "$DEMO/work/demo_aged/run-01/clips" --no-audio
```

It prints the same lines, into the next free folder:

```text
OK demo_clip01.mp4 (not deinterlaced: idet read it undetermined)
OK demo_clip02.mp4 (not deinterlaced: idet read it undetermined)
OK demo_clip03.mp4 (not deinterlaced: idet read it undetermined)
OK demo_clip04.mp4 (not deinterlaced: idet read it undetermined)
-> $DEMO/work/demo_aged/run-01/clean-2
```

Its `clean.json` records the audio under `settings` as `"codec": "copy"` with a null
`filter` and `bitrate`, where the default run's reads `"codec": "aac"`, the chain as
its `filter`, and `"bitrate": "192k"`. Each cleaned clip's sound is now the source's,
packet for packet, and its length is still within a frame of its source's.
