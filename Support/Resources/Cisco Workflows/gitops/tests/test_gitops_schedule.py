"""Tests for gitops_schedule.py."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import gitops_schedule as gs  # noqa: E402

NOW = datetime(2027, 2, 1, 9, 7, tzinfo=timezone.utc)


class ScheduleTests(unittest.TestCase):
    def test_view(self):
        view = gs.schedule_view(NOW)
        self.assertEqual(view["when"], [gs.WHEN_ON_MERGE, gs.WHEN_SCHEDULED])
        self.assertEqual(len(view["dates"]), gs.HORIZON_DAYS + 1)
        self.assertEqual(view["dates"][0], "2027-02-01 Mon")
        self.assertEqual(view["dates"], sorted(view["dates"]))  # the prompt sorts them alphabetically
        self.assertEqual((len(view["times"]), view["times"][1], view["times"][-1]), (96, "00:15", "23:45"))
        self.assertEqual(view["timezones"][0], "Europe/London")

    def test_on_merge(self):
        self.assertEqual(gs.schedule_resolve(gs.WHEN_ON_MERGE, "", "", "", NOW)["implement_at"], "on-merge")
        self.assertEqual(gs.schedule_resolve("", "", "", "", NOW)["mode"], "on-merge")

    def test_scheduled_times_are_converted_to_utc(self):
        winter = gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-02-12 Fri", "22:00", "Europe/London", NOW)
        self.assertEqual(winter["implement_at"], "2027-02-12T22:00:00Z")
        ny = gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-02-12 Fri", "22:00", "America/New_York", NOW)
        self.assertEqual(ny["implement_at"], "2027-02-13T03:00:00Z")
        self.assertIn("(03:00 UTC)", ny["display"])
        summer_now = datetime(2027, 6, 1, 8, 0, tzinfo=timezone.utc)
        summer = gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-06-10 Thu", "22:00", "Europe/London", summer_now)
        self.assertEqual(summer["implement_at"], "2027-06-10T21:00:00Z")

    def test_rejected_choices(self):
        cases = [
            ("2027-02-01 Mon", "09:15", "UTC", "at least 30 minutes"),
            ("2027-03-01 Mon", "09:15", "UTC", "at most 14 days"),
            ("2027-02-01 Mon", "12:10", "UTC", "15-minute steps"),
            ("2027-02-02", "12:00", "UTC", "date from the list"),
            ("2027-02-02 Tue", "12:00", "Mars/Base", "time zone"),
        ]
        for date, time, zone, message in cases:
            with self.assertRaises(gs.ScheduleError) as ctx:
                gs.schedule_resolve(gs.WHEN_SCHEDULED, date, time, zone, NOW)
            self.assertIn(message, str(ctx.exception))
        with self.assertRaises(gs.ScheduleError):
            gs.schedule_resolve("tomorrow", "", "", "", NOW)

    def test_clock_change_gap(self):
        now = datetime(2027, 3, 20, 0, 0, tzinfo=timezone.utc)
        with self.assertRaises(gs.ScheduleError) as ctx:
            gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-03-28 Sun", "01:30", "Europe/London", now)
        self.assertIn("clock change", str(ctx.exception))




class ScheduleStepTests(unittest.TestCase):
    def test_view_and_resolve_as_text(self):
        import json
        view = gs.schedule_step(["view", "Europe/London"])
        self.assertEqual(json.loads(view["when_options"]), [gs.WHEN_ON_MERGE, gs.WHEN_SCHEDULED])
        self.assertEqual(json.loads(view["timezones"])[0], "Europe/London")
        out = gs.schedule_step(["resolve", json.dumps([gs.WHEN_ON_MERGE]), "", "", ""])
        self.assertEqual((out["implement_at"], out["next_step"]), ("on-merge", "done"))
        bad = gs.schedule_step(["resolve", gs.WHEN_SCHEDULED, "2000-01-03 Mon", "10:00", "UTC"])
        self.assertEqual(bad["next_step"], "error")
        self.assertIn("at least 30 minutes", bad["error"])
        self.assertEqual(set(view), set(gs.SCHEDULE_OUTPUTS))
        self.assertIn("date and time", view["date_body"])

    def test_when_asks_the_date_only_for_a_scheduled_change(self):
        import json
        merge = gs.schedule_step(["when", json.dumps([gs.WHEN_ON_MERGE])])
        self.assertEqual((merge["next_step"], merge["implement_at"]), ("done", "on-merge"))
        self.assertEqual(gs.schedule_step(["when", gs.WHEN_SCHEDULED])["next_step"], "date")
        self.assertEqual(gs.schedule_step(["when", "sometime"])["next_step"], "error")


if __name__ == "__main__":
    unittest.main()
