# Cronfire

A cron next-fire calculator that **explains** timezone and daylight-saving
edge cases instead of silently guessing. Give it a five-field cron
expression, an IANA timezone, and explicit policies for the two ways local
time can betray a schedule — a wall-clock time that never occurs (clocks
jump forward) and one that occurs twice (clocks fall back) — and it prints
the next fire times in local time and UTC, with a plain-language note for
every fire that is not completely regular.

**Lane:** Precision
**Team:** Se Nguyen (solo) — senguyen72@gmail.com
**Built during:** Code Olympics Winter Championship 2026. All code was
written after the 2026-12-19 01:00 (UTC+7) kickoff; see the commit history.

## How to run

Requirements: Python ≥ 3.9, standard library only (no packages to install).
Cronfire reads the operating system's timezone database through
`zoneinfo`; on Windows, which ships no system tz database, install the
`tzdata` package or run on Linux/macOS.

```bash
python3 cronfire.py "30 2 * * *" --tz America/New_York --from 2026-03-07 --count 3 --explain
```

```
2026-03-07T02:30:00-05:00  (2026-03-07T07:30Z)  regular local time
2026-03-08 02:30 America/New_York  SKIPPED  2026-03-08 02:30 does not exist in America/New_York (clocks jump forward 1:00:00); skipped (gap=skip)
2026-03-09T02:30:00-04:00  (2026-03-09T06:30Z)  regular local time
2026-03-10T02:30:00-04:00  (2026-03-10T06:30Z)  regular local time
```

On 2026-03-08, New York clocks jump from 02:00 EST to 03:00 EDT, so the
02:30 job has no instant to run at. `--explain` shows it as SKIPPED rather
than dropping it silently; `--gap shift` would instead move it forward by
the size of the jump, to 03:30 EDT.

A repeated local time, with both occurrences requested:

```bash
python3 cronfire.py "30 1 * * *" --tz America/New_York --from 2026-11-01 --count 2 --overlap both
```

```
2026-11-01T01:30:00-04:00  (2026-11-01T05:30Z)  ambiguous local time; first of two occurrences
2026-11-01T01:30:00-05:00  (2026-11-01T06:30Z)  ambiguous local time; second of two occurrences
```

Calendar edges work the way cron users expect — and impossible schedules
are reported, not looped on forever:

```bash
python3 cronfire.py "0 0 29 2 *" --tz Asia/Bangkok --from 2025-01-01 --count 2
# 2028-02-29T00:00:00+07:00  (2028-02-28T17:00Z)
# 2032-02-29T00:00:00+07:00  (2032-02-28T17:00Z)

python3 cronfire.py "0 0 31 2 *" --from 2026-01-01
# cronfire: error: only 0 fire(s) for '0 0 31 2 *' in UTC within 60 years
# after 2026-01-01T00:00:00+00:00; the schedule may be impossible
# (e.g. February 31)        [exit code 2]
```

Options: `--tz` (IANA name, default `UTC`), `--from` (ISO 8601 start; a
naive value is read as wall time in `--tz` — and refused if that wall time
is nonexistent or ambiguous there, rather than guessed; default now), `--count`
(1–1000, default 5), `--gap skip|shift`, `--overlap first|second|both`,
`--explain`.

### As a library

```python
from datetime import datetime, timezone
from cronfire import next_fires

for fire in next_fires("30 2 * * *", "America/New_York",
                       datetime(2026, 3, 7, tzinfo=timezone.utc),
                       count=3, gap="shift", include_skipped=True):
    print(fire.when, fire.kind, fire.note)
```

## How to run the tests

```bash
python3 -m unittest discover -s tests -v
```

71 tests, all passing, standard library only. The suite includes a
brute-force cross-check: 60 seeded random expressions are compared against
an independent minute-by-minute scan.

## Key decisions

- **POSIX DOM/DOW semantics.** When both day-of-month and day-of-week are
  restricted (neither is `*`), a day matches if *either* matches — so
  `0 0 13 * FRI` fires on every Friday *and* every 13th. `*/2` counts as
  restricted, and so does `*/1` (a documented divergence from cronie's
  star-flag rule: `0 0 */1 * MON` fires daily here). This is the classic cron behaviour and the single most
  common source of "my job ran on the wrong day", so it is tested
  explicitly.
- **DST gap policy is explicit, never silent.** `gap=skip` (default) drops
  a fire whose local time never occurs, and `--explain` / `include_skipped`
  lists every such skipped fire — in wall-clock order, up to the last fire
  shown — as SKIPPED with the reason. `gap=shift` moves it forward by the
  exact size of the clock jump (1 hour in New York, 30 minutes in
  Australia/Lord_Howe, 24 hours for Pacific/Apia's skipped 2011-12-30),
  preserving "minutes past the jump". If a shifted fire lands on the same
  instant as a regular fire, both are kept and both are explained.
- **DST overlap policy is explicit.** `overlap=first` (default),
  `second`, or `both` for a repeated local time. The two occurrences are
  distinguished by UTC offset in the output.
- **Classification by round-trip.** A wall time is tested by converting
  both of its `fold` values through UTC and back: both valid with
  different offsets means ambiguous, neither valid means nonexistent,
  otherwise regular. No transition tables are hard-coded; any IANA zone
  works, including historical oddities.
- **Hostile input is refused, not guessed.** Empty expressions, wrong
  field counts (including a seconds field), step 0, reversed ranges
  (`FRI-SUN` — write `5-7`), out-of-range values, empty list items,
  unknown names, `@reboot` (it has no calendar fire time), Quartz
  extensions (`?`, `L`, `W`, `#`), unknown timezones, naive start
  datetimes, and oversized inputs (expression > 1000 chars, count > 1000)
  all raise a specific error; the CLI exits with code 2.
- **Impossible schedules terminate.** The search horizon is 60 years
  (enough for Feb 29 across a non-leap century, 2096 → 2104, many times
  over), so `0 0 31 2 *` errors clearly instead of hanging.
- **Small on purpose.** The whole calculator plus CLI is one
  standard-library-only file, `cronfire.py`, at 293 lines (`wc -l`), no
  line over 120 characters — built to Precision standards while staying
  inside Sprint's 300-line discipline.

## Edge cases covered by tests

- DST gaps and overlaps in America/New_York, Europe/London,
  Australia/Lord_Howe (30-minute shifts), Pacific/Apia (whole skipped
  day), Africa/Casablanca (negative DST for Ramadan), and Asia/Bangkok
  (no DST); gap boundary minutes; starting between
  the two occurrences of a repeated time; shift landing on an existing
  fire.
- Feb 29 in leap years and across the non-leap year 2100; day 31 skipping
  short months; impossible dates (Feb 30/31, Apr 31) raising `NoFireError`;
  an impossible day-of-month rescued by the DOM/DOW OR rule.
- Sunday as 0, 7, and `SUN`; `5-7` for Friday–Sunday; month/weekday names,
  case-insensitively; steps, ranges, lists, `5/20` meaning `5-max/20`;
  duplicate list values; all seven `@macros`; strictly-after semantics
  including a start time with seconds; year boundary.
- The hostile-input list above, each rejected with a specific message;
  dates at the edge of representable time (years 1 and 9999, starts and
  fires whose UTC instant falls outside that range) handled without
  tracebacks.
- 60 random expressions cross-checked against a brute-force minute scan.

## Known limitations

- Five fields only: no seconds field, no year field, no Quartz extensions
  (`?`, `L`, `W`, `#`) — these are rejected with an explanation rather
  than misinterpreted.
- `@reboot` is rejected: it depends on daemon startup, not the calendar.
- A single call returns at most 1000 fires and searches 60 years ahead,
  so a very rare schedule with a huge count (e.g. 1000 Feb-29 fires)
  raises `NoFireError` stating how many were found.
- Results are only as current as the operating system's tz database.
- Instants whose UTC equivalent falls outside years 1–9999 cannot be
  represented and are treated as outside the search horizon.

## AI use disclosure

This project was built with an AI assistant (Muse) working under the
team member's direction: the idea, lane strategy, and semantics choices
(DOM/DOW OR, gap/overlap policies, refuse-don't-guess input handling) were
specified in a written plan before kickoff, and the AI drafted the code,
tests, and this README after kickoff. Every claim in this README — test
count, line count, example output — was verified by actually running the
code. The team member reviewed the plan and retains final say on
submission, and can explain the code: it is a single 293-line file built
around one round-trip classification trick described above.

## Demo

The CLI commands above are the demo: clone, run them, and compare. No
server, account, or API key is involved.
