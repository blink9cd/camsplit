# dock_kit: the drainer

How the one drainer runs the queue, stops a job and records what it finds. The rest
of the kit is in [dock_kit.md](dock_kit.md).

## The drainer

One drainer runs at a time: whoever holds the private `run_lock` on `drain.lock`. It never
waits for the lock; a drainer that finds it held returns at once, having run nothing,
because the holder will run the queue. Holding it, the drainer loops: take the oldest
pending job, claim it, run it, append its history record, post its notification, finish
it, until the queue is empty. Before its first listing under a freshly taken lock it
records each stranded `running/` job (below); later listings do not look, since by then
`running/` holds only the drainer's own claim. Then it releases the lock and lists `pending/` once more, without the
lock (`pending_names`); if anything is there it tries the lock again and goes on.

**Why no job is stranded at the handoff.** Every enqueuer writes its job before it tries
the lock. Take a job written at any moment:

- While the drainer holds the lock and before its last listing: that listing sees it.
- After the last listing but before the release: the re-check after release sees it.
- After the release: the enqueuer's own try finds the lock free and drains, or loses to
  another drainer that has just taken it, which lists the queue under the lock.

In every case someone holding the lock lists the queue after the job exists. The one
remaining gap, a re-check that sees a job and then loses the lock, is the third case
again: whoever won the lock runs it.

Each history append also takes the history lock, `history.lock`, for its one write, so a
`--mode forget` rewriting the file never loses it; the wait is a moment, never a run (see
"Queue and history" in [dock_kit.md](dock_kit.md)). A forget may leave a cleared line,
`{"cleared_newest": "<item>"}`, which is no record: the drainer only appends, so it never
reads one, and the record it appends for that item supersedes the line, so the item's new
run offers its actions again. A remove (`--mode remove`) takes no
lock, so it never turns a drainer away and cannot open a gap here. A job it unlinks after a listing fails its claim (`claim_waiting` gives
`None`), and the drainer skips it, with no record and no notification, and goes on.

**Running one item.** The item is checked against the manifest again when it is run,
since it may have moved or changed since it was queued; the command is the argv of the
action the job names, run under that action's timeout with the tool's process tree killed
past it, and the summary is filled by that action's summary rule. A job naming an action
the manifest does not declare is refused before anything runs.

**Settings, checked before each job.** When the manifest declares `settings`
(`dock_kit_manifest.md`), the drainer reads `tool-settings.json` afresh for every job,
after the checks above and before the command starts, so a value changed while the queue
drains applies to the next job. A stored value that no longer passes its declaration (a
choice no longer listed, a number out of bounds, a folder that is gone or not a full
path, a required value that is blank) fails that job alone, with exit `-3` and the
summary `refused: setting "<label>": <why>`, naming the first failing setting in
declaration order; a values file that cannot be read as one (a link, over its cap, not
JSON, or not its shape) fails it as `refused: settings file: <why>`. Either way the
command is not started, and the next job is checked afresh. Values that pass fill
`{settings}`, each value one whole argv part. A manifest without settings reads no file.

`{python}` is the
interpreter the drainer is given, and each `{python:<role>}` the one its `roles` give
that role (a `""` entry there takes `{python}`'s place); a command naming a role with no
interpreter fails that job alone, with exit `-2` and the summary `could not run: missing
interpreter`. The tool starts in a session of its own, so its pid is its process group,
the group a Stop signals. Its stdout is read as it comes, line by line (see "Running and
progress"), and kept whole, up to 4 MiB, for the summary; anything past that is dropped,
and the count dropped is written to the kit's stderr. Its stderr is captured too, the last
64 KiB, for a failed run's reason, then written through to the kit's own stderr once the
run ends (a timed-out run's partial stderr included), so a person running the kit by hand
still sees it; a copy that does not end its line is ended, so the `announced` line after
it starts on its own. A run that ends
another way than by exiting is recorded with a negative exit code the kit chose, and is a
failed item like any non-zero exit.

**What a record keeps.** Besides the summary, a record keeps `values`, the named groups
and sums of the last stdout line the summary pattern matches (empty when none matches),
and, when the job's action has a record rule, `record`: the last stdout line its pattern
matches gives the folder, joined with its `file`. The rule is the action's own `record`
when it names one, else the manifest's top-level `record` (`Manifest.record_for`). A path that is absolute or holds a `..`
part is dropped, as the history's own rule drops it. A run killed at its timeout has no
whole stdout to read, so it keeps the record `running.json` named (below). When the rule
reads the record under a `folder` setting (`under_setting`), the record also keeps
`record_base`, that folder's real path at the job's start, and the record path is relative
to it; a record with no record path keeps no base. The key is written only when set, so a
history without such records reads and writes as before. A reader drops a `record_base`
that is not an absolute path, and the record path with it.

**Running and progress.** While a job runs, `running.json` holds its `job_id`, `action`,
`item`, `started`, the tool's process group `pgid`, the drainer's own `drainer_pid`, and
`progress`: `null` until a stdout line matches the action's `progress` pattern, then that
rule's template filled from the line; `progress_values`: `null` until then, then the
pattern's named groups that filled it, each as text (an unmatched one empty); and
`record`: `null` until the first streamed stdout line the action's record pattern
matches whose path passes the same check as the history's, then that record file,
relative to the item, kept for the rest of the run; and `record_base`: the folder the
record is read under when the action's rule names `under_setting`, from the start of the
run, else left out (so a kit from before the base, which refuses a key it does not know,
still reads the file). A later matching line changes
nothing, and one that fails the check is ignored. A `running.json` from a drainer from
before `record`, `progress_values` or `record_base` was kept reads with each it lacks
`null`.

What a run's stdout puts in the file is capped as it is written, because a reader
refuses a `running.json` past 64 KiB (`MAX_RUNNING_BYTES`), and a refused file reads as
nothing running: the status shows no job, and Stop answers that the job is not running.
A stdout line may be 64 KiB, and the progress values repeat its groups, so uncapped one
line could pass it. The text caps are counted in characters and the values budget in
encoded bytes, with the kit's one cutting rule (the notifications', in `dock_kit.md`): a
text past its cap is cut to it, ending in an ellipsis.

| Field | Cap |
| --- | --- |
| `progress` | 512 characters, cut |
| Each `progress_values` value | 64 characters, cut |
| `progress_values`, all together | 8 KiB as encoded; a group that would pass it is left out, and the next is tried |
| `record` | 1024 characters; a longer path is ignored like one that fails the check, and the cap also holds for the record a timed-out run keeps |

JSON escapes a character to at most 12 bytes (an astral one, as a surrogate pair), so
these fields take under 27 KiB at their worst, leaving room for an item path of 1024
characters escaped the same way. As a last resort, a `running.json` that would still be
too large is written without its progress, then without its record and its base too; one whose job
alone would not fit (an item path tens of KiB long) is not written, which fails the job
as `could not run: ValueError`, as any failure writing it at the start does (below).

The file is written when the tool starts and rewritten only when the progress text or its
values change or the record is first known, each time replaced whole in one rename at
mode `0o600`, so a reader needs no lock. It is removed however the run ends: an exit, a
timeout, or an error. A failure writing it at the start fails the job before the tool has
done anything, since a run that cannot be stopped must not go on; a failure rewriting it
for progress is written to stderr as `could not update running.json: <error type>` and
the run goes on, since killing a tool mid-write over a progress line would do more harm
than a stale one. A reader treats anything that is not exactly this shape as absent, and
a `pgid` below 2 as well: 0 would aim a signal at the reader's own group, and 1 at every
process it may signal. A drainer just past the lock removes any `running.json` and
`stop-request` a stopped drainer left, since nothing of its own runs yet.

**Stop.** `dk_stop.stop(state, job_id, spec, seams)` holds no lock (the drainer holds it
for the whole run) and acts only when five checks agree: the id is a job id,
`running.json` names that job, its file is in `running/`, someone holds the drain lock,
and the drainer `running.json` names is alive. A stale `running.json` left by a crashed
drainer fails the last two, so a stale file can never steer a signal at a reused process
group (a live run still has the races under "Known races" below).
Each failed check raises `StopRefused` with its reason, before anything is written or
sent. Then, in order:

1. It writes `stop-request`, holding the job id alone, whole, at mode `0o600`, so the
   drainer that sees the run end knows why.
2. It sends the action's `stop.signal` to the whole process group, so a tool's helpers
   stop too. `SIGINT` lets a tool that saves files in place finish the save in hand.
3. It polls the group, every 0.1 s doubling to 2 s, until `stop.grace_seconds` have
   passed, and answers `stopped` as soon as the group is gone.
4. Past the grace it sends `SIGKILL` to the group and answers `killed after <N> s`.

A group already gone at either signal is `stopped`, not an error. A signal answered with
`EPERM` means the group is still there (see the zombie leader below), so the schedule goes
on: after the action's signal it keeps polling, and after `SIGKILL` it answers `killed
after <N> s`. When a run ends and
`stop-request` names its job, the drainer records exit `-4`, `stopped before it
finished`, whatever the tool's exit was (a tool that catches `SIGINT` may exit 130 or
even 0), notifies it, and removes the request. The request is removed however the job's
handling ends, a failed history append included; one written for a job that had already
ended names no running job and is removed by the next drainer.

**Known races.** Stop holds no lock, so three races stay open, each accepted:

- **Process-group id reuse.** The run can end, and its group id be reused, between the
  checks and the first `killpg`, or during the poll (up to 2 s per interval), so a signal
  could reach an unrelated group. Accepted because the window is the few milliseconds
  after the checks plus one poll interval, macOS hands out process ids in rising order and
  rarely wraps that fast, and closing it would need a pidfd-like handle macOS lacks.
- **The `run_lock.is_held` probe.** The probe takes the drain lock and drops it at once.
  If it holds the lock just as a drainer re-acquires after its release (the re-check loop
  in `dk_drain.py`), that drainer loses and returns, and a job queued in that instant waits
  until the next enqueue or drain. Accepted because Stop probes only while a job runs,
  the window is a single lock attempt, and the job is delayed, never lost.
- **The zombie leader.** macOS answers `killpg` with `EPERM` while a group's only member is
  its unreaped leader, and Stop counts `EPERM` as alive, so it can wait out its grace for
  a group that is already done, then answer `killed after <N> s`. Accepted because the
  drainer's stream reaps the leader as the run ends, which ends the wait in practice, and
  counting `EPERM` as gone would risk calling a live group stopped.

**No single item may block the queue.** Any error raised while handling one job, from the
check against the manifest through building its argv, running it and reading its summary
(an item that can no longer be read, a command that cannot start, anything unforeseen),
is that job's failed record, with exit code `-2` and the summary `could not run: <error
type>`. The type alone is shown, since an error's text may hold a path naming the home
folder. The job is notified like any other and finished, and the next job runs.

| Exit code | Summary | Meaning |
| --- | --- | --- |
| `-1` | `timed out after <N> s` | The run passed `timeout_seconds` and was killed. |
| `-2` | `could not run: <error type>` | Handling the job raised (an unreadable item, a command that could not start), or its command names an interpreter role with none given (`could not run: missing interpreter`, or `could not run: missing interpreter (roles.json unreadable)` when the CLI's drain could not read the recorded roles). |
| `-3` | `refused: <reason>` | The manifest does not take the item, it no longer exists, it declares no such action (`refused: no action <name>`), or a stored setting fails its check (`refused: setting "<label>": <why>`, or `refused: settings file: <why>`). |
| `-4` | `stopped before it finished` | A Stop asked the run to end, or the job was found stranded in `running/` and was not run again. |

Each item gets one history record and one notification whatever its outcome, so a
failure is seen and the queue goes on.

**Stranded jobs.** A job is left in `running/` when its drainer is stopped mid-run. Stop
from Finder's menu-bar gear was observed to kill the whole run, kit and tool alike. A
crash of the kit (killed, or out of memory) leaves the job the same way, but not
necessarily the tool: the tool runs in a session of its own, so it may still be running.
The kit cannot tell a Stop from a crash, so it treats them alike. The next drainer,
holding the lock, records each such job in the history with exit code `-4` and the
summary `stopped before it finished`, removes its file, and announces it once: handed to
the app under its job id when the app may take it, else one notification titled with the
item's name. The record's start and end times are both the time it
was recorded, since the run's real start is not kept. Its `record` (and `record_base`)
is the one the stopped drainer's `running.json` named, when that file names the same job id (it is read
before the stale file is removed), and `null` otherwise. It never runs the job: a person
who wants the item run drops it again, and if the tool from a crashed run is still
going, that drop meets whatever guard the tool keeps against two runs on one item (a
lock of its own, say). These records come back with the drain's others, so the CLI
prints them and counts them as failed, and `--mode status` shows them like any other
row. A failure recording one stranded job (a history append that fails, say) is written
to stderr as `could not record stranded <job id>: <error type>`; its file stays where
the next drainer will find it, and the drain goes on to the others and to the queue. The
file is removed before the notification is posted, so one that cannot be removed is
recorded again by each later drainer but never notified again.

**Which way a result went.** After announcing each job's result, a run's or a stranded
job's, the drainer writes `announced <job id>: <answer>` to its stderr, where the answer
is `app` (handed to the app), `runner` (posted as the runner's own notification), or
`none` (both failed). A notification that never showed can then be traced to its route.

**A stopped queue.** Only an error outside any one job (taking the lock, listing the
queue, appending the history) stops the drain. The lock is released, one notification
titled with the manifest's `action_title` says `queue stopped: <error type>`, and the CLI
prints the items run before the stop and exits 2. A job claimed when its history append
failed stays in `running/`, where the next drainer records it as stopped.

**A second record after a crash.** The history record is appended before the job file is
removed, so a crash between the two leaves the job in `running/`: the next drainer records
it as stopped, and the history holds its real record and a stopped one. This is accepted;
it is never lost, and it is never run twice.

The Quick Action's shell step waits while its drainer runs, which is the progress signal
(Finder shows its gear in the menu bar); no detached process is ever started.
