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
        self.assertEqual((view["dates"][0], view["dates"][-1]), ("2027-02-01 Mon", "2027-02-15 Mon"))
        # 03:00 UTC is still 31 January in the US and already 1 February in Sydney: both are listed.
        early = gs.schedule_view(datetime(2027, 2, 1, 3, 0, tzinfo=timezone.utc))
        self.assertEqual((early["dates"][0], early["dates"][-1]), ("2027-01-31 Sun", "2027-02-15 Mon"))
        self.assertEqual(view["dates"], sorted(view["dates"]))  # the prompt sorts them alphabetically
        self.assertEqual((len(view["times"]), view["times"][1], view["times"][-1]), (96, "00:15", "23:45"))
        self.assertEqual(view["timezones"], sorted(view["timezones"]))
        self.assertIn("UTC", view["timezones"])
        self.assertIn("US Eastern (EST/EDT)", view["timezones"])

    def test_on_merge(self):
        self.assertEqual(gs.schedule_resolve(gs.WHEN_ON_MERGE, "", "", "", NOW)["implement_at"], "on-merge")
        self.assertEqual(gs.schedule_resolve("", "", "", "", NOW)["mode"], "on-merge")

    def test_scheduled_times_are_converted_to_utc(self):
        winter = gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-02-12 Fri", "22:00", "UK (GMT/BST)", NOW)
        self.assertEqual(winter["implement_at"], "2027-02-12T22:00:00Z")
        ny = gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-02-12 Fri", "22:00", "US Eastern (EST/EDT)", NOW)
        self.assertEqual((ny["implement_at"], ny["timezone"]), ("2027-02-13T03:00:00Z", "America/New_York"))
        self.assertEqual(ny["display"], "Fri 12 Feb 2027 22:00 EST (03:00 UTC)")
        utc = gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-02-12 Fri", "22:00", "UTC", NOW)
        self.assertEqual((utc["implement_at"], utc["display"]), ("2027-02-12T22:00:00Z", "Fri 12 Feb 2027 22:00 UTC"))
        summer_now = datetime(2027, 6, 1, 8, 0, tzinfo=timezone.utc)
        summer = gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-06-10 Thu", "22:00", "UK (GMT/BST)", summer_now)
        self.assertEqual(summer["implement_at"], "2027-06-10T21:00:00Z")
        self.assertIn("22:00 BST", summer["display"])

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
            gs.schedule_resolve(gs.WHEN_SCHEDULED, "2027-03-28 Sun", "01:30", "UK (GMT/BST)", now)
        self.assertIn("clock change", str(ctx.exception))




class ScheduleStepTests(unittest.TestCase):
    def test_view_and_resolve_as_text(self):
        import json
        view = gs.schedule_step(["view"])
        self.assertEqual(json.loads(view["when_options"]), [gs.WHEN_ON_MERGE, gs.WHEN_SCHEDULED])
        self.assertIn("US Eastern (EST/EDT)", json.loads(view["timezones"]))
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
