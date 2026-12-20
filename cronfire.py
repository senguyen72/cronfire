"""Cronfire: cron next-fire calculator that explains timezone/DST edges.
Standard library only; five-field cron plus @macros; each result carries a note."""
from __future__ import annotations

import argparse, sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__version__ = "1.0.0"
MACROS = {"@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *",
          "@weekly": "0 0 * * 0", "@daily": "0 0 * * *", "@midnight": "0 0 * * *",
          "@hourly": "0 * * * *"}
MONTHS = {n: i + 1 for i, n in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
WEEKDAYS = {n: i for i, n in enumerate("SUN MON TUE WED THU FRI SAT".split())}
# (field name, lowest value, highest value, name table); dow 0 and 7 = Sunday
FIELDS = (("minute", 0, 59, {}), ("hour", 0, 23, {}), ("day-of-month", 1, 31, {}),
          ("month", 1, 12, MONTHS), ("day-of-week", 0, 7, WEEKDAYS))
MAX_EXPRESSION_CHARS, MAX_COUNT = 1000, 1000
GAP_POLICIES, OVERLAP_POLICIES = ("skip", "shift"), ("first", "second", "both")

class CronError(ValueError):
    """The expression, timezone, or arguments are invalid."""
class NoFireError(CronError):
    """No (further) fire time exists inside the search horizon."""

@dataclass(frozen=True)
class Fire:
    when: datetime  # aware, in the requested timezone
    note: str
    kind: str = "fire"  # "fire" or "skipped"

    @property
    def utc(self) -> datetime:
        return self.when.astimezone(timezone.utc)

def _value(token, field, lo, hi, names):
    if token.upper() in names:
        return names[token.upper()]
    if not token.isascii() or not token.isdigit() or len(token) > 9:
        raise CronError(f"invalid {field} value: {token!r}")
    value = int(token)
    if not lo <= value <= hi:
        raise CronError(f"{field} value {value} out of range {lo}-{hi}")
    return value

def _parse_field(text, field, lo, hi, names):
    values, parts = set(), text.split(",")
    if len(parts) > 200:
        raise CronError(f"{field} field has too many list items")
    for part in parts:
        if not part:
            raise CronError(f"empty list item in {field} field: {text!r}")
        base, slash, step_text = part.partition("/")
        step = 1
        if slash:
            if not step_text.isascii() or not step_text.isdigit() or len(step_text) > 9:
                raise CronError(f"invalid step in {field} field: {part!r}")
            step = int(step_text)
            if step == 0:
                raise CronError(f"step must be at least 1 in {field}: {part!r}")
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            low_text, _, high_text = base.partition("-")
            if not low_text or not high_text or "-" in high_text:
                raise CronError(f"invalid range in {field} field: {part!r}")
            start = _value(low_text, field, lo, hi, names)
            end = _value(high_text, field, lo, hi, names)
            if start > end:
                hint = " (write FRI-SUN as 5-7)" if field == "day-of-week" else ""
                raise CronError(f"reversed range in {field}: {part!r}{hint}")
        elif base:
            start = _value(base, field, lo, hi, names)
            end = hi if slash else start  # "5/15" means "5-max/15"
        else:
            raise CronError(f"missing value before '/' in {field}: {part!r}")
        values.update(range(start, end + 1, step))
    if field == "day-of-week":
        values = {0 if v == 7 else v for v in values}
    return frozenset(values)

@dataclass(frozen=True)
class CronExpr:
    source: str
    minutes: frozenset
    hours: frozenset
    days_of_month: frozenset
    months: frozenset
    days_of_week: frozenset
    # restricted = the field text is not exactly "*"
    dom_restricted: bool
    dow_restricted: bool

    @classmethod
    def parse(cls, expression):
        if not isinstance(expression, str) or not expression.isascii():
            raise CronError("cron expression must be a plain ASCII string")
        if len(expression) > MAX_EXPRESSION_CHARS:
            raise CronError(f"expression longer than {MAX_EXPRESSION_CHARS} characters")
        text = expression.strip()
        if not text:
            raise CronError("cron expression is empty")
        if text.startswith("@"):
            if text.lower() == "@reboot":
                raise CronError("@reboot runs at daemon startup; it has no calendar fire time")
            if text.lower() not in MACROS:
                raise CronError(f"unknown macro: {text!r}")
            text = MACROS[text.lower()]
        scrubbed = text.upper()
        for name in list(MONTHS) + list(WEEKDAYS):  # WED/JUL are not Quartz
            scrubbed = scrubbed.replace(name, "")
        for char in "?LW#":
            if char in scrubbed:
                raise CronError(f"{char!r} is a Quartz-style extension, not supported")
        fields = text.split()
        if len(fields) != 5:
            raise CronError("expected 5 fields (minute hour day-of-month month "
                            f"day-of-week), got {len(fields)}: {expression!r}")
        p = [_parse_field(f, *spec) for f, spec in zip(fields, FIELDS)]
        return cls(expression.strip(), p[0], p[1], p[2], p[3], p[4],
                   fields[2] != "*", fields[4] != "*")

    def day_matches(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        dom_ok = day.day in self.days_of_month
        dow_ok = (day.weekday() + 1) % 7 in self.days_of_week  # Sun=0..Sat=6
        # POSIX cron: both restricted -> OR; otherwise the restricted one rules
        return (dom_ok or dow_ok) if self.dom_restricted and self.dow_restricted else dom_ok and dow_ok

def _resolve(naive, tz, gap, overlap):
    """Map one wall time to (sort_key_utc, Fire) pairs, classifying it by round-tripping
    both folds through UTC: both valid, different offsets = ambiguous; neither = nonexistent."""
    valid, overflowed = [], False
    for fold in (0, 1):
        aware = naive.replace(tzinfo=tz, fold=fold)
        try:
            back = aware.astimezone(timezone.utc).astimezone(tz)
        except OverflowError:  # instant outside years 1-9999 in UTC
            overflowed = True
            continue
        if back.replace(tzinfo=None) == naive and back.utcoffset() == aware.utcoffset():
            valid.append(aware)
    if not valid and overflowed:
        return []  # no representable instant; outside the search horizon
    if valid and len({a.utcoffset() for a in valid}) == 1:
        fire = Fire(valid[0], "regular local time")
        return [(fire.utc, fire)]
    if len(valid) == 2:  # ambiguous: this wall time happens twice
        first, second = valid
        chosen = {
            "first": [(first, f"ambiguous; first occurrence (UTC{first:%z}), overlap=first")],
            "second": [(second, f"ambiguous; second occurrence (UTC{second:%z}), overlap=second")],
            "both": [(first, "ambiguous local time; first of two occurrences"),
                     (second, "ambiguous local time; second of two occurrences")],
        }[overlap]
        return [(Fire(w, n).utc, Fire(w, n)) for w, n in chosen]
    # Nonexistent: fold=0/1 carry pre-/post-jump offsets; difference = jump size.
    jump = naive.replace(tzinfo=tz, fold=1).utcoffset() - naive.replace(tzinfo=tz, fold=0).utcoffset()
    label = f"{naive:%Y-%m-%d %H:%M} does not exist in {tz} (clocks jump forward {jump})"
    if gap == "shift" and jump > timedelta(0):
        try: shifted = _resolve(naive + jump, tz, "skip", overlap)
        except OverflowError: shifted = []
        out = [(key, Fire(f.when, f"{label}; shifted forward by {jump} (gap=shift)"))
               for key, f in shifted if f.kind == "fire"]
        if out:
            return out
    skipped = Fire(naive.replace(tzinfo=tz, fold=0), f"{label}; skipped (gap=skip)", "skipped")
    return [(skipped.utc, skipped)]

def _load_timezone(tz):
    if isinstance(tz, tzinfo):
        return tz
    if not isinstance(tz, str) or not tz:
        raise CronError("timezone must be an IANA name such as 'Europe/London'")
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise CronError(f"unknown timezone: {tz!r}") from exc

def next_fires(expression, tz, start, count=5, gap="skip", overlap="first",
               include_skipped=False):
    """Next `count` fires strictly after aware datetime `start`. gap="skip"|"shift"
    handles a local time that never occurs (shift moves it forward by the clock jump);
    overlap="first"|"second"|"both" handles a repeated local time. include_skipped
    interleaves skipped fires (not counted) up to the last fire's wall time.
    NoFireError if `count` fires do not occur within the 60-year search horizon."""
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_COUNT:
        raise CronError(f"count must be an integer between 1 and {MAX_COUNT}")
    for name, value, allowed in (("gap", gap, GAP_POLICIES),
                                 ("overlap", overlap, OVERLAP_POLICIES)):
        if value not in allowed:
            raise CronError(f"{name} must be one of {allowed}, got {value!r}")
    if not isinstance(start, datetime) or start.utcoffset() is None:
        raise CronError("start must be a timezone-aware datetime")
    expr = expression if isinstance(expression, CronExpr) else CronExpr.parse(expression)
    zone = _load_timezone(tz)
    try: start_utc = start.astimezone(timezone.utc)
    except OverflowError: start_utc = None  # start outside years 1-9999 UTC
    try: local_start = start.astimezone(zone).replace(tzinfo=None)
    except OverflowError: local_start = datetime.min if start.year < 5000 else datetime.max
    # Start days early: a shifted fire's wall date can precede the local start.
    local_day = local_start.date()
    first_day = local_day - timedelta(days=min(3, local_day.toordinal() - 1))
    horizon_days = 366 * 60  # covers Feb 29 across a non-leap century
    scan_days = min(horizon_days, (date.max - first_day).days + 1)
    events, fires_found, stop_after = [], 0, None
    for offset in range(scan_days):
        day = first_day + timedelta(days=offset)
        if stop_after is not None and day > stop_after:
            break
        if not expr.day_matches(day):
            continue
        for hour in sorted(expr.hours):
            for minute in sorted(expr.minutes):
                naive = datetime(day.year, day.month, day.day, hour, minute)
                for key, fire in _resolve(naive, zone, gap, overlap):
                    if (key > start_utc) if start_utc else start.year < 5000:
                        events.append((key, len(events), fire))
                        fires_found += fire.kind == "fire"
        if fires_found >= count and stop_after is None:
            # Later wall days can yield earlier instants: scan extra days.
            stop_after = date.fromordinal(min(date.max.toordinal(), day.toordinal() + 3))
    events.sort(key=lambda item: (item[0], item[1]))
    fires = [f for _, _, f in events if f.kind == "fire"][:count]
    taken, result = len(fires), fires
    if taken == count and include_skipped:
        start_wall = local_start
        wall = lambda f: f.when.replace(tzinfo=None)  # noqa: E731
        pending = sorted((f for _, _, f in events if f.kind == "skipped"
                          and start_wall < wall(f) <= wall(fires[-1])), key=wall)
        result = []
        for fire in fires:
            while pending and wall(pending[0]) <= wall(fire):
                result.append(pending.pop(0))
            result.append(fire)
        result.extend(pending)
    if taken < count:
        raise NoFireError(
            f"only {taken} fire(s) for {expr.source!r} in {zone} within "
            f"{horizon_days // 366} years after {start.isoformat()}; the "
            "schedule may be impossible (e.g. February 31)")
    return result

def main(argv=None):
    parser = argparse.ArgumentParser(prog="cronfire", description="Next fire times, with DST explanations.")
    parser.add_argument("expression", help="5-field cron expression or @macro")
    parser.add_argument("--tz", default="UTC", help="IANA timezone (UTC)")
    parser.add_argument("--from", dest="start", metavar="ISO", help="start, ISO 8601; naive = wall time in --tz")
    parser.add_argument("--count", type=int, default=5, help=f"fires to show (1-{MAX_COUNT})")
    parser.add_argument("--gap", choices=GAP_POLICIES, default="skip", help="nonexistent local time: skip or shift")
    parser.add_argument("--overlap", choices=OVERLAP_POLICIES, default="first", help="repeated local time policy")
    parser.add_argument("--explain", action="store_true", help="note every fire; list skipped nonexistent ones")
    parser.add_argument("--version", action="version", version=f"cronfire {__version__}")
    args = parser.parse_args(argv)
    try:
        zone = _load_timezone(args.tz)
        if args.start is None:
            start = datetime.now(zone)
        else:
            raw = args.start[:-1] + "+00:00" if args.start.endswith("Z") else args.start
            start = datetime.fromisoformat(raw)
            if start.utcoffset() is None:
                probe = _resolve(start, zone, "skip", "both")
                if not probe:
                    raise CronError(f"--from {args.start} is too close to the "
                                    f"edge of representable time in {args.tz}")
                if probe[0][1].kind == "skipped" or len(probe) > 1:
                    raise CronError(f"--from {args.start} is nonexistent or "
                                    f"ambiguous in {args.tz}; add a UTC offset")
                start = start.replace(tzinfo=zone)
        fires = next_fires(args.expression, zone, start, count=args.count,
                           gap=args.gap, overlap=args.overlap,
                           include_skipped=args.explain)
    except (CronError, ValueError, OverflowError) as exc:
        print(f"cronfire: error: {exc}", file=sys.stderr)
        return 2
    try:
        for fire in fires:
            if fire.kind == "skipped":
                print(f"{fire.when:%Y-%m-%d %H:%M} {args.tz}  SKIPPED  {fire.note}")
            else:
                line = f"{fire.when.isoformat()}  ({fire.utc:%Y-%m-%dT%H:%MZ})"
                if args.explain or fire.note != "regular local time":
                    line += f"  {fire.note}"
                print(line)
    except BrokenPipeError:
        pass  # downstream closed the pipe; exit quietly
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
