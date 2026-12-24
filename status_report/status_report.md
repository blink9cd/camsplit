# status_report

A tool's health as rows and reasons, printed as text or as the one JSON object a tray
reads. A library, not a CLI: there is nothing to run.

## Why it exists

The menu-bar kit's status module (`menubar_kit/src/mk_status.py`) held both the report
types and the macOS checks that fill them. The checks import `app_bundle`,
`app_location`, and `launchd_agent`, which a tray on another platform must not load, yet
that tray prints the very same report. This folder holds the platform-neutral half once,
using only the standard library; `mk_status` imports it and re-exports every name, so its
callers did not change. One copy, not two: the JSON a client parses cannot drift between
platforms.

## Surface

| Name | What it is |
| --- | --- |
| `Reason` | one thing wrong: `kind` (`NEEDS_ATTENTION` or `CANNOT_JUDGE`) and `text`; any other kind is a `ValueError`. `timed_out=True` marks a `CANNOT_JUDGE` whose check only ran out of time. `prefixed(text)` puts words before the reason's own and keeps both the kind and that mark, for a tray that names which part a reason came from |
| `StatusReport` | `tool`, `rows` (each a `Row`, a label and a value), `reasons`, `off`; its `exit_code` and `verdict` follow the worst reason |
| `off_report` | the report of an agent the user switched off: exit 0, verdict `off`, no reasons |
| `report_json` | the report as one line of ASCII JSON, keys always in one order |
| `format_lines` | the text form: the verdict line (led by the tool name or a `stem`), the reasons, then a Markdown table of the rows |
| constants | `JSON_FORMAT`, `NEEDS_ATTENTION`, `CANNOT_JUDGE`, `EXIT_HEALTHY`, `EXIT_ATTENTION`, `EXIT_CANNOT_JUDGE`, `EXIT_TIMED_OUT`, `OFF_VERDICT`, `OFF_SUMMARY`, `LATE_HEADING` |

"Cannot judge" (exit 2) outranks "needs attention" (exit 1): a check that got no answer
says less than one that found a problem, so the report must not claim to know. An off
report with reasons is refused, since its exit code would contradict its verdict.

**A timeout is not an answer.** When reasons marked `timed_out` are the only ones, the report
exits `EXIT_TIMED_OUT` (75, the conventional "temporary failure, try again") and its verdict
still reads "cannot judge". Any other reason decides the code as if the timeout were not
there, so a real fault beside it exits 1. A client that accepts only 0, 1, and 2 must learn 75.
`launchd_agent.EXIT_TIMED_OUT` is the same number; this module repeats it because it must load
where that one cannot, and `menubar_kit`'s tests hold them equal.

In the text form, a timeout beside a real reason is printed after it, under a
`Ran out of time:` heading and without its kind. `agent_status` compares a row's reasons to know
whether anything new is wrong: it reads that heading as a partial answer, so a slow read is
neither a new cause nor a sign that an old one is gone. Timeouts that are the only reasons stay
under the verdict, since exit 75 already says it. Every reason's text is printed on one line,
its line breaks as spaces: a line inside one could read as a heading and hide the reasons after
it. The JSON keeps the text as given.

## The JSON object

`report_json` builds `format`, `tool`, `exit_code`, `verdict`, `summary`, `rows` and
`reasons`, in that order. A timeout shows only in `exit_code`: a reason's object is its
`kind` and `text`. The summary is the text of the first reason that decided the
exit code, so a slow read listed before a crash never hides the crash; or the verdict when
there is no reason, or `off (switched off)` for an off report. ASCII escapes keep any line
break and non-ASCII letter inside the one line, so a client reads exactly one line.

## Use

Put this folder on `sys.path` (the kit's library lookup does that for `mk_status`), then:

```python
import status_report

report = status_report.StatusReport(
    "exampletool",
    (("agent", "loaded"),),
    (status_report.Reason(status_report.NEEDS_ATTENTION, "the sample needs a look"),),
)
print(status_report.report_json(report))
```

## Tests

`test_status_report.py` imports the module with the macOS-only modules blocked in
`sys.modules`, and compares `report_json` and `format_lines` against golden strings
captured from `mk_status` before the move. The kit's own `test_mk_status.py` still
exercises the same names through `mk_status`'s re-exports.
