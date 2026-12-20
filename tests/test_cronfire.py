"""Tests for Cronfire. Run: python3 -m unittest discover -s tests -v"""
import random
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cronfire import CronError, CronExpr, NoFireError, next_fires  # noqa: E402

UTC = timezone.utc


def at(text, tz="UTC"):
    """Aware start instant from an ISO string read in tz if naive."""
    start = datetime.fromisoformat(text)
    return start if start.utcoffset() is not None \
        else start.replace(tzinfo=ZoneInfo(tz))


def fires(expr, start, tz="UTC", **kw):
    return next_fires(expr, tz, at(start, tz), **kw)


def walls(expr, start, tz="UTC", **kw):
    return [f.when.strftime("%Y-%m-%d %H:%M") for f in fires(expr, start, tz, **kw)]


class TestBasics(unittest.TestCase):
    def test_every_minute_strictly_after(self):
        self.assertEqual(walls("* * * * *", "2026-01-01T10:00", count=3),
                         ["2026-01-01 10:01", "2026-01-01 10:02",
                          "2026-01-01 10:03"])

    def test_start_with_seconds(self):
        self.assertEqual(walls("0 * * * *", "2026-01-01T10:00:30", count=1),
                         ["2026-01-01 11:00"])

    def test_daily_and_year_boundary(self):
        self.assertEqual(walls("30 23 31 12 *", "2026-01-01", count=2),
                         ["2026-12-31 23:30", "2027-12-31 23:30"])

    def test_steps_ranges_lists(self):
        self.assertEqual(
            walls("*/15 9-17/2 * * MON-FRI", "2026-12-18T16:50", count=3),
            ["2026-12-18 17:00", "2026-12-18 17:15", "2026-12-18 17:30"])

    def test_value_slash_step_means_to_max(self):
        expr = CronExpr.parse("5/20 * * * *")
        self.assertEqual(sorted(expr.minutes), [5, 25, 45])

    def test_wed_and_jul_names_not_quartz(self):
        # W in WED and L in JUL must not trip the Quartz-extension check.
        self.assertEqual(CronExpr.parse("0 0 * JUL WED").months, frozenset({7}))
        self.assertEqual(walls("0 0 * * WED", "2026-12-19", count=1),
                         ["2026-12-23 00:00"])
        self.assertEqual(walls("0 0 * * MON-WED", "2026-12-19", count=1),
                         ["2026-12-21 00:00"])

    def test_names_case_insensitive(self):
        expr = CronExpr.parse("0 0 * jan mon")
        self.assertEqual(expr.months, frozenset({1}))
        self.assertEqual(expr.days_of_week, frozenset({1}))

    def test_sunday_zero_and_seven(self):
        for dow in ("0", "7", "SUN"):
            self.assertEqual(
                walls(f"0 12 * * {dow}", "2026-12-19", count=1),
                ["2026-12-20 12:00"], dow)  # 2026-12-20 is a Sunday

    def test_friday_to_sunday_as_5_7(self):
        self.assertEqual(walls("0 12 * * 5-7", "2026-12-17T13:00", count=3),
                         ["2026-12-18 12:00", "2026-12-19 12:00",
                          "2026-12-20 12:00"])

    def test_duplicate_list_values_deduped(self):
        self.assertEqual(walls("0,0,0 12 * * *", "2026-01-01", count=2),
                         ["2026-01-01 12:00", "2026-01-02 12:00"])

    def test_macros(self):
        cases = {"@hourly": "2026-01-01 01:00", "@daily": "2026-01-02 00:00",
                 "@midnight": "2026-01-02 00:00", "@weekly": "2026-01-04 00:00",
                 "@monthly": "2026-02-01 00:00", "@yearly": "2027-01-01 00:00",
                 "@annually": "2027-01-01 00:00"}
        for macro, expected in cases.items():  # 2026-01-01 is a Thursday
            self.assertEqual(walls(macro, "2026-01-01T00:30", count=1),
                             [expected], macro)

    def test_results_sorted_and_aware(self):
        result = fires("*/7 */5 * * *", "2026-06-01", "Europe/London", count=50)
        self.assertTrue(all(f.when.utcoffset() is not None for f in result))
        self.assertEqual([f.utc for f in result],
                         sorted(f.utc for f in result))


class TestDomDowSemantics(unittest.TestCase):
    def test_both_restricted_means_or(self):
        # 13th of month OR Friday: Dec 2026 Fridays 4/11/18/25, 13th Sunday.
        self.assertEqual(walls("0 0 13 * FRI", "2026-12-01", count=4),
                         ["2026-12-04 00:00", "2026-12-11 00:00",
                          "2026-12-13 00:00", "2026-12-18 00:00"])

    def test_dom_only(self):
        self.assertEqual(walls("0 0 13 * *", "2026-12-01", count=2),
                         ["2026-12-13 00:00", "2027-01-13 00:00"])

    def test_dow_only(self):
        self.assertEqual(walls("0 0 * * FRI", "2026-12-01", count=2),
                         ["2026-12-04 00:00", "2026-12-11 00:00"])

    def test_step_dom_is_restricted(self):
        # */2 dom = odd days; restricted, so OR with Monday applies.
        # Odd days fire; Monday 2026-12-14 (even) also fires via OR.
        result = walls("0 0 */2 * MON", "2026-11-30", count=8)
        self.assertEqual(result[-2:], ["2026-12-13 00:00", "2026-12-14 00:00"])


class TestCalendarEdges(unittest.TestCase):
    def test_feb_29_leap_years_only(self):
        self.assertEqual(walls("0 0 29 2 *", "2025-01-01", count=3),
                         ["2028-02-29 00:00", "2032-02-29 00:00",
                          "2036-02-29 00:00"])

    def test_feb_29_across_non_leap_century(self):
        # 2100 is not a leap year: 2096 -> 2104 is an 8-year gap.
        self.assertEqual(walls("0 0 29 2 *", "2097-01-01", count=1),
                         ["2104-02-29 00:00"])

    def test_many_feb_29_fires_within_horizon(self):
        result = walls("0 0 29 2 *", "2026-01-01", count=15)
        self.assertEqual(result[-1], "2084-02-29 00:00")

    def test_month_end_31_skips_short_months(self):
        self.assertEqual(walls("0 0 31 * *", "2026-01-30", count=3),
                         ["2026-01-31 00:00", "2026-03-31 00:00",
                          "2026-05-31 00:00"])

    def test_impossible_dates_raise_no_fire(self):
        for expr in ("0 0 31 2 *", "0 0 30 2 *", "0 0 31 4 *", "0 0 31 2,4,6,9,11 *"):
            with self.assertRaises(NoFireError, msg=expr):
                fires(expr, "2026-01-01", count=1)

    def test_april_31_via_or_still_fires_on_dow(self):
        # DOM impossible but DOW restricted too, so OR saves the schedule.
        self.assertEqual(walls("0 0 31 4 MON", "2026-04-01", count=1),
                         ["2026-04-06 00:00"])


class TestDstGap(unittest.TestCase):
    NY = "America/New_York"  # 2026-03-08 02:00 EST -> 03:00 EDT

    def test_gap_skipped_by_default(self):
        result = fires("30 2 * * *", "2026-03-07", self.NY, count=2)
        self.assertEqual([f.when.isoformat() for f in result],
                         ["2026-03-07T02:30:00-05:00",
                          "2026-03-09T02:30:00-04:00"])

    def test_gap_skip_is_reported_when_explaining(self):
        result = fires("30 2 * * *", "2026-03-07", self.NY, count=2,
                       include_skipped=True)
        self.assertEqual([f.kind for f in result], ["fire", "skipped", "fire"])
        self.assertIn("does not exist", result[1].note)
        self.assertIn("skipped", result[1].note)

    def test_gap_shift_moves_by_jump_size(self):
        result = fires("30 2 * * *", "2026-03-08", self.NY, count=1, gap="shift")
        self.assertEqual(result[0].when.isoformat(), "2026-03-08T03:30:00-04:00")
        self.assertIn("shifted forward", result[0].note)

    def test_gap_boundaries(self):
        # 01:59 exists (EST), 02:00-02:59 do not, 03:00 exists (EDT).
        result = fires("59 1,2,3 * * *", "2026-03-08", self.NY, count=2)
        self.assertEqual([f.when.isoformat() for f in result],
                         ["2026-03-08T01:59:00-05:00",
                          "2026-03-08T03:59:00-04:00"])

    def test_london_gap(self):
        # 2026-03-29 01:00 GMT -> 02:00 BST: 01:30 does not exist.
        result = fires("30 1 * * *", "2026-03-28", "Europe/London", count=2)
        self.assertEqual([f.when.isoformat() for f in result],
                         ["2026-03-28T01:30:00+00:00",
                          "2026-03-30T01:30:00+01:00"])

    def test_lord_howe_half_hour_gap(self):
        # 2026-10-04 02:00 +10:30 -> 02:30 +11:00: 02:15 does not exist.
        result = fires("15 2 * * *", "2026-10-04", "Australia/Lord_Howe",
                       count=1, gap="shift")
        self.assertEqual(result[0].when.isoformat(),
                         "2026-10-04T02:45:00+11:00")
        self.assertIn("0:30:00", result[0].note)

    def test_apia_whole_day_skipped(self):
        # Pacific/Apia skipped 2011-12-30 entirely (-10:00 -> +14:00).
        result = fires("0 12 * * *", "2011-12-29", "Pacific/Apia", count=2,
                       include_skipped=True)
        self.assertEqual([(f.kind, f.when.strftime("%Y-%m-%d")) for f in result],
                         [("fire", "2011-12-29"), ("skipped", "2011-12-30"),
                          ("fire", "2011-12-31")])
        shifted = fires("0 12 * * *", "2011-12-30", "Pacific/Apia", count=1,
                        gap="shift")
        self.assertEqual(shifted[0].when.isoformat(),
                         "2011-12-31T12:00:00+14:00")

    def test_shift_can_duplicate_an_existing_fire(self):
        # 02:30 shifted to 03:30 EDT and a real 03:30 both fire; both kept.
        result = fires("30 2,3 * * *", "2026-03-08", self.NY, count=2,
                       gap="shift")
        self.assertEqual([f.when.isoformat() for f in result],
                         ["2026-03-08T03:30:00-04:00"] * 2)
        self.assertIn("shifted", result[1].note + result[0].note)


class TestDstOverlap(unittest.TestCase):
    NY = "America/New_York"  # 2026-11-01 02:00 EDT -> 01:00 EST

    def test_overlap_first_by_default(self):
        result = fires("30 1 * * *", "2026-11-01", self.NY, count=1)
        self.assertEqual(result[0].when.isoformat(), "2026-11-01T01:30:00-04:00")
        self.assertIn("first occurrence", result[0].note)

    def test_overlap_second(self):
        result = fires("30 1 * * *", "2026-11-01", self.NY, count=1,
                       overlap="second")
        self.assertEqual(result[0].when.isoformat(), "2026-11-01T01:30:00-05:00")

    def test_overlap_both_one_hour_apart_in_utc(self):
        result = fires("30 1 * * *", "2026-11-01", self.NY, count=2,
                       overlap="both")
        self.assertEqual([f.utc.hour for f in result], [5, 6])
        self.assertTrue(all("ambiguous" in f.note for f in result))

    def test_start_between_the_two_occurrences(self):
        # Start after the first 01:30 EDT (05:30Z); both -> second remains.
        result = next_fires("30 1 * * *", self.NY,
                            datetime(2026, 11, 1, 6, 0, tzinfo=UTC),
                            count=1, overlap="both")
        self.assertEqual(result[0].when.isoformat(), "2026-11-01T01:30:00-05:00")

    def test_london_overlap(self):
        # 2026-10-25 02:00 BST -> 01:00 GMT: 01:30 happens at +01 then +00.
        result = fires("30 1 * * *", "2026-10-25", "Europe/London", count=2,
                       overlap="both")
        self.assertEqual([f.when.isoformat() for f in result],
                         ["2026-10-25T01:30:00+01:00",
                          "2026-10-25T01:30:00+00:00"])

    def test_lord_howe_half_hour_overlap(self):
        # 2026-04-05 02:00 +11:00 -> 01:30 +10:30: 01:45 repeats, 30m apart.
        result = fires("45 1 * * *", "2026-04-05", "Australia/Lord_Howe",
                       count=2, overlap="both")
        self.assertEqual([f.when.isoformat() for f in result],
                         ["2026-04-05T01:45:00+11:00",
                          "2026-04-05T01:45:00+10:30"])
        self.assertEqual(result[1].utc - result[0].utc, timedelta(minutes=30))

    def test_casablanca_negative_dst(self):
        # Morocco falls back for Ramadan: 2026-02-15 02:30 repeats
        # (+01:00 then +00:00), the reverse of northern-hemisphere DST.
        result = fires("30 2 * * *", "2026-02-15", "Africa/Casablanca",
                       count=2, overlap="both")
        self.assertEqual([f.when.isoformat() for f in result],
                         ["2026-02-15T02:30:00+01:00",
                          "2026-02-15T02:30:00+00:00"])

    def test_kathmandu_three_quarter_hour_offset(self):
        result = fires("0 0 * * *", "2026-01-01", "Asia/Kathmandu", count=1)
        self.assertEqual(result[0].when.utcoffset(), timedelta(hours=5, minutes=45))

    def test_no_dst_timezone_is_regular(self):
        result = fires("30 2 * * *", "2026-03-07", "Asia/Bangkok", count=3)
        self.assertEqual([f.when.utcoffset() for f in result],
                         [timedelta(hours=7)] * 3)
        self.assertTrue(all(f.note == "regular local time" for f in result))


class TestZoneSweep(unittest.TestCase):
    def test_daily_across_2026_sorted_in_many_zones(self):
        zones = ["UTC", "America/New_York", "America/Santiago",
                 "Europe/London", "Europe/Berlin", "Africa/Casablanca",
                 "Asia/Bangkok", "Asia/Kathmandu", "Australia/Lord_Howe",
                 "Australia/Sydney", "Pacific/Apia", "Pacific/Chatham",
                 "Antarctica/Troll", "America/St_Johns"]
        for tz in zones:
            result = fires("30 2 * * *", "2026-01-01", tz, count=370,
                           gap="shift", overlap="both")
            self.assertEqual([f.utc for f in result],
                             sorted(f.utc for f in result), tz)


class TestReviewerFindings(unittest.TestCase):
    def test_skipped_all_listed_in_wall_order(self):
        # Every minute of the NY gap hour is listed before the 03:00 fire.
        result = fires("* * * * *", "2026-03-08T01:59", "America/New_York",
                       count=2, include_skipped=True)
        kinds = [f.kind for f in result]
        self.assertEqual(kinds, ["skipped"] * 60 + ["fire", "fire"])
        self.assertEqual(result[0].when.strftime("%H:%M"), "02:00")
        self.assertEqual(result[59].when.strftime("%H:%M"), "02:59")

    def test_skipped_apia_whole_day_all_listed(self):
        result = next_fires("* * * * *", "Pacific/Apia",
                            datetime(2011, 12, 30, 9, 59, tzinfo=UTC),
                            count=1, include_skipped=True)
        self.assertEqual([f.kind for f in result].count("skipped"), 1440)
        self.assertEqual(result[-1].when.strftime("%Y-%m-%d %H:%M"),
                         "2011-12-31 00:00")

    def test_skipped_before_start_not_listed(self):
        result = fires("30 2 * * *", "2026-03-08T03:15", "America/New_York",
                       count=1, include_skipped=True)
        self.assertEqual([f.kind for f in result], ["fire"])
        self.assertEqual(result[0].when.strftime("%Y-%m-%d"), "2026-03-09")

    def test_date_boundaries_raise_cron_error_not_overflow(self):
        with self.assertRaises(NoFireError):
            next_fires("0 0 1 1 *", "UTC",
                       datetime(9990, 1, 1, tzinfo=UTC), count=20)
        result = next_fires("* * * * *", "UTC",
                            datetime(1, 1, 1, tzinfo=UTC), count=1)
        self.assertEqual(result[0].when.year, 1)

    def test_fixed_offset_tzinfo_accepted(self):
        result = next_fires("@daily", timezone(timedelta(hours=7)),
                            datetime(2026, 1, 1, tzinfo=UTC), count=1)
        self.assertEqual(result[0].when.utcoffset(), timedelta(hours=7))

    def test_last_day_of_year_9999_fires(self):
        # stop_after = day + 3 must not overflow past date.max.
        result = next_fires("* * * * *", "UTC",
                            datetime(9999, 12, 31, 23, 50, tzinfo=UTC),
                            count=5)
        self.assertEqual(result[-1].when.minute, 55)

    def test_fire_beyond_utc_range_is_no_fire_not_overflow(self):
        # 9999-12-31 23:59 at UTC-12 is in year 10000 UTC: unrepresentable.
        with self.assertRaises(NoFireError):
            next_fires("59 23 * * *", "Etc/GMT+12",
                       datetime(9999, 12, 31, 12, 0, tzinfo=UTC), count=1)

    def test_start_outside_utc_range(self):
        from datetime import timezone as tz_mod
        # Start instant after datetime.max UTC: nothing can follow it.
        with self.assertRaises(NoFireError):
            next_fires("* * * * *", "UTC",
                       datetime(9999, 12, 31, 23, 59,
                                tzinfo=tz_mod(timedelta(hours=-12))), count=1)
        # Start instant before year 1 UTC: first representable fire wins.
        result = next_fires("* * * * *", "UTC",
                            datetime(1, 1, 1, 0, 30,
                                     tzinfo=tz_mod(timedelta(hours=14))),
                            count=1)
        self.assertEqual(result[0].when, datetime(1, 1, 1, tzinfo=UTC))

    def test_year_one_in_ahead_timezone(self):
        # Tokyo LMT is +09:18:59 in year 1; wall times before 09:19 that
        # day fall in year 0 UTC and must be skipped, not overflow.
        result = next_fires("* * * * *", "Asia/Tokyo",
                            datetime(1, 1, 1, tzinfo=UTC), count=1)
        self.assertEqual(result[0].when.strftime("%H:%M"), "09:19")

    def test_star_slash_one_counts_as_restricted(self):
        # Documented divergence from cronie: */1 is restricted, so OR
        # semantics make this fire daily, not only on Mondays.
        self.assertEqual(walls("0 0 */1 * MON", "2026-12-19", count=3),
                         ["2026-12-20 00:00", "2026-12-21 00:00",
                          "2026-12-22 00:00"])


class TestHostileInput(unittest.TestCase):
    def assert_bad(self, expr):
        with self.assertRaises(CronError, msg=repr(expr)):
            CronExpr.parse(expr)

    def test_empty_and_wrong_field_counts(self):
        for expr in ("", "   ", "* * * *", "* * * * * *", "0 0 0 * * *",
                     "@daily extra", "@"):
            self.assert_bad(expr)

    def test_out_of_range_values(self):
        for expr in ("60 * * * *", "* 24 * * *", "* * 0 * *", "* * 32 * *",
                     "* * * 13 *", "* * * 0 *", "* * * * 8"):
            self.assert_bad(expr)

    def test_bad_steps_and_ranges(self):
        for expr in ("*/0 * * * *", "*/-1 * * * *", "*/x * * * *",
                     "5-1 * * * *", "FRI-SUN * * * *".replace("FRI-SUN", "0 0 * * FRI-SUN"),
                     "1-2-3 * * * *", "-5 * * * *", "5- * * * *",
                     "/5 * * * *", "5/ * * * *", "5//2 * * * *"):
            self.assert_bad(expr)

    def test_bad_lists_and_names(self):
        for expr in ("1,,2 * * * *", ",1 * * * *", "1, * * * *",
                     "0 0 * FOO *", "0 0 * * FUNDAY", "JAN * * * *",
                     "0 0 * * JAN", "+5 * * * *", "5.5 * * * *",
                     "0x10 * * * *", "５ * * * *"):  # full-width digit
            self.assert_bad(expr)

    def test_quartz_extensions_rejected_clearly(self):
        for expr in ("0 0 ? * MON", "0 0 L * *", "0 0 15W * *",
                     "0 0 * * 5#3"):
            with self.assertRaisesRegex(CronError, "Quartz", msg=expr):
                CronExpr.parse(expr)

    def test_macros_rejected(self):
        self.assert_bad("@reboot")
        self.assert_bad("@sometimes")
        with self.assertRaisesRegex(CronError, "daemon startup"):
            CronExpr.parse("@reboot")

    def test_huge_inputs_rejected(self):
        self.assert_bad("* " * 600 + "* * *")
        self.assert_bad("9" * 5000 + " * * * *")
        self.assert_bad(",".join(["1"] * 300) + " * * * *")
        self.assert_bad("*/999999999999 * * * *")

    def test_non_string_expression(self):
        for expr in (None, 42, ["* * * * *"]):
            with self.assertRaises(CronError):
                CronExpr.parse(expr)

    def test_bad_timezone(self):
        for tz in ("Not/AZone", "", "../etc/passwd", None, 42):
            with self.assertRaises(CronError, msg=repr(tz)):
                next_fires("* * * * *", tz, datetime(2026, 1, 1, tzinfo=UTC),
                           count=1)

    def test_bad_count_and_policies(self):
        for kw in ({"count": 0}, {"count": -1}, {"count": 1001},
                   {"count": True}, {"count": 1.5}, {"gap": "explode"},
                   {"overlap": "third"}):
            with self.assertRaises(CronError, msg=str(kw)):
                fires("* * * * *", "2026-01-01", **kw)

    def test_naive_start_rejected(self):
        with self.assertRaises(CronError):
            next_fires("* * * * *", "UTC", datetime(2026, 1, 1), count=1)


class TestBruteForceCrossCheck(unittest.TestCase):
    """Compare against a naive minute-by-minute scan in UTC (no DST there),
    where matching is recomputed independently from the parsed field sets."""

    def test_random_expressions_match_minute_scan(self):
        rng = random.Random(20261219)
        start = datetime(2026, 1, 1, tzinfo=UTC)
        for _ in range(60):
            expr = CronExpr.parse(
                f"{rng.choice(['*', '*/7', '3,17,42', '10-20'])} "
                f"{rng.choice(['*', '*/5', '0,12', '9-17'])} "
                f"{rng.choice(['*', '1', '15', '28-31'])} "
                f"{rng.choice(['*', '2', '1,6,12'])} "
                f"{rng.choice(['*', '0', '1-5', '6'])}")
            expected, t = [], start
            while len(expected) < 5 and t < start + timedelta(days=400):
                t += timedelta(minutes=1)
                if (t.minute in expr.minutes and t.hour in expr.hours
                        and expr.day_matches(t.date())):
                    expected.append(t)
            got = [f.utc for f in next_fires(expr, "UTC", start, count=5)]
            self.assertEqual(got, expected, expr.source)


class TestCli(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "cronfire.py", *args],
                              cwd=self.ROOT, capture_output=True, text=True,
                              timeout=30)

    def test_cli_dst_explain(self):
        proc = self.run_cli("30 2 * * *", "--tz", "America/New_York",
                            "--from", "2026-03-07", "--count", "2", "--explain")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("SKIPPED", proc.stdout)
        self.assertIn("2026-03-09T02:30:00-04:00", proc.stdout)

    def test_cli_bad_expression_exit_2(self):
        proc = self.run_cli("99 * * * *")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("out of range", proc.stderr)

    def test_cli_impossible_schedule_exit_2(self):
        proc = self.run_cli("0 0 31 2 *", "--from", "2026-01-01")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("impossible", proc.stderr)

    def test_cli_naive_from_in_gap_refused(self):
        proc = self.run_cli("30 2 * * *", "--tz", "America/New_York",
                            "--from", "2026-03-08T02:30")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("nonexistent or ambiguous", proc.stderr)

    def test_cli_naive_from_ambiguous_refused(self):
        proc = self.run_cli("30 1 * * *", "--tz", "America/New_York",
                            "--from", "2026-11-01T01:30")
        self.assertEqual(proc.returncode, 2)

    def test_cli_year_9999_no_traceback(self):
        proc = self.run_cli("* * * * *", "--from", "9999-12-31T23:59")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)

    def test_cli_last_day_no_traceback(self):
        proc = self.run_cli("* * * * *", "--from", "9999-12-31T23:50",
                            "--count", "5")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("9999-12-31T23:55", proc.stdout)

    def test_cli_naive_from_beyond_utc_range_exit_2(self):
        proc = self.run_cli("* * * * *", "--tz", "Pacific/Niue",
                            "--from", "9999-12-31T23:30", "--count", "1")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)

    def test_cli_z_suffix_start(self):
        proc = self.run_cli("@daily", "--from", "2026-01-01T00:00:00Z",
                            "--count", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("2026-01-02T00:00:00+00:00", proc.stdout)


if __name__ == "__main__":
    unittest.main()
