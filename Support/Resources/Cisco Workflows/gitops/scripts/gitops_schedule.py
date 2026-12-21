#!/usr/bin/env python3
"""Change scheduling for the Cisco Workflows "GitOps-ScheduleChange" sub-workflow.

The prompt offers dropdowns (Cisco Workflows has no date or time input):
When, Date, Time (15-minute slots) and Time zone. schedule_resolve() turns the
answers into a UTC time for the pull request's gitops block, or "on-merge".

The GitOps Dispatcher checks for due changes every 15 minutes, so a change
starts at the first check at or after its time. Standard library only.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None
    ZoneInfoNotFoundError = KeyError

WHEN_ON_MERGE = "as soon as it is merged"
WHEN_SCHEDULED = "at a date and time I choose"
# The Timezone dropdown: the label the operator sees, and the time zone it stands for.
# The prompt lists the labels in alphabetical order.
TIMEZONES = [
    ("UTC", "UTC"),
    ("US Eastern (EST/EDT)", "America/New_York"),
    ("US Central (CST/CDT)", "America/Chicago"),
    ("US Pacific (PST/PDT)", "America/Los_Angeles"),
    ("UK (GMT/BST)", "Europe/London"),
    ("Central Europe (CET/CEST)", "Europe/Paris"),
    ("Singapore (SGT)", "Asia/Singapore"),
    ("Japan (JST)", "Asia/Tokyo"),
    ("Australia Eastern (AEST/AEDT)", "Australia/Sydney"),
]
SLOT_MINUTES = 15
LEAD_MINUTES = 30
HORIZON_DAYS = 14

# Prompt dropdowns list their options in alphabetical order, so a date label starts with
# the date ("2027-02-12 Fri"): alphabetical order is then also date order.
_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2}) [A-Z][a-z]{2}")
_TIME_RE = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")


class ScheduleError(ValueError):
    """The chosen schedule is not valid."""


def _zone(name):
    if name == "UTC":
        return timezone.utc
    if ZoneInfo is None:
        raise ScheduleError("only UTC is available on this system")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ScheduleError(f"unknown time zone {name}") from None


def available_timezones():
    """{label: time zone} for the TIMEZONES this Python can resolve (UTC always)."""
    found = {}
    for label, name in TIMEZONES:
        try:
            _zone(name)
            found[label] = name
        except ScheduleError:
            continue
    return found


def _zone_name(choice):
    """The time zone for a dropdown label (or a time zone name), or None."""
    zones = available_timezones()
    choice = (choice or "").strip()
    return zones.get(choice) or (choice if choice in zones.values() else None)


def _now(now):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ScheduleError("now must include a time zone")
    return now.astimezone(timezone.utc)


def schedule_view(now=None, days=HORIZON_DAYS, slot=SLOT_MINUTES, error="", context=""):
    """Options and text for the two schedule prompts. error is the reason the last answer was refused.

    Every field of a Cisco Workflows prompt must be filled in, so "Ask When" has only the
    When choice, and "Ask Date and Time" (shown only for a scheduled change) the rest.
    """
    zones = available_timezones()
    # "Today" differs between the time zones: list every date that is today in one of them.
    todays = [_now(now).astimezone(_zone(name)).date() for name in zones.values()]
    first, last = min(todays), max(todays) + timedelta(days=days)
    dates = [(first + timedelta(days=i)).strftime("%Y-%m-%d %a") for i in range((last - first).days + 1)]
    times = [f"{m // 60:02d}:{m % 60:02d}" for m in range(0, 24 * 60, slot)]
    zones = sorted(zones)
    body = ([context, ""] if context else []) + ([f"**Not accepted:** {error}", ""] if error else []) + [
        "**When should this change go live?**",
        "",
        f"- **{WHEN_ON_MERGE}**: it deploys right after the pull request is merged.",
        f"- **{WHEN_SCHEDULED}**: the next form asks for the date, time and time zone.",
    ]
    date_body = ([context, ""] if context else []) + [
        "**Choose the date and time the change goes live.**",
        "",
        f"The time must be at least {LEAD_MINUTES} minutes from now and at most {days} days ahead.",
        "The pull request must be merged before that time. The GitOps Dispatcher checks every "
        f"{SLOT_MINUTES} minutes, so the change starts within {SLOT_MINUTES} minutes of the time you pick.",
    ]
    return {"title": "Schedule the change", "when": [WHEN_ON_MERGE, WHEN_SCHEDULED],
            "dates": dates, "times": times, "timezones": zones, "body": "\n".join(body),
            "date_body": "\n".join(date_body)}


def schedule_resolve(when, date_label, time_label, tz_name, now=None,
                     lead=LEAD_MINUTES, horizon=HORIZON_DAYS):
    """Turn the prompt answers into {mode, implement_at, timezone, display}."""
    when = (when or "").strip()
    if when in ("", WHEN_ON_MERGE):
        return {"mode": "on-merge", "implement_at": "on-merge", "timezone": "UTC",
                "display": "as soon as the pull request is merged"}
    if when != WHEN_SCHEDULED:
        raise ScheduleError("choose when the change should go live")
    tz_name = _zone_name(tz_name)
    if not tz_name:
        raise ScheduleError("choose a time zone from the list")
    date_match = _DATE_RE.fullmatch((date_label or "").strip())
    time_match = _TIME_RE.fullmatch((time_label or "").strip())
    if not date_match:
        raise ScheduleError("choose a date from the list")
    if not time_match or int(time_match.group(2)) % SLOT_MINUTES:
        raise ScheduleError(f"choose a time from the list ({SLOT_MINUTES}-minute steps)")
    zone = _zone(tz_name)
    try:
        local = datetime(int(date_match.group(1)), int(date_match.group(2)), int(date_match.group(3)),
                         int(time_match.group(1)), int(time_match.group(2)), tzinfo=zone)
    except ValueError:
        raise ScheduleError("that date does not exist") from None
    utc = local.astimezone(timezone.utc)
    if utc.astimezone(zone).replace(tzinfo=None) != local.replace(tzinfo=None):
        raise ScheduleError("that local time does not exist on that day (clock change); choose another time")
    now = _now(now)
    if utc < now + timedelta(minutes=lead):
        raise ScheduleError(f"the time must be at least {lead} minutes from now")
    if utc > now + timedelta(days=horizon):
        raise ScheduleError(f"the time must be at most {horizon} days from now")
    stamp = utc.strftime("%Y-%m-%dT%H:%M:00Z")
    display = local.strftime("%a %d %b %Y %H:%M") + f" {local.tzname() or tz_name}"
    if tz_name != "UTC":
        display += f" ({utc.strftime('%H:%M')} UTC)"
    return {"mode": "scheduled", "implement_at": stamp, "timezone": tz_name, "display": display}


# --------------------------------------------------------------------------
# Cisco Workflows entry point
# --------------------------------------------------------------------------
# The "GitOps-ScheduleChange" sub-workflow runs this file in a Python activity
# and calls schedule_step() with the script arguments (the answers). The
# outputs are read back as these Python variables (arrays as JSON text):
SCHEDULE_OUTPUTS = ("when_options", "dates", "times", "timezones", "title", "body", "date_body",
                    "implement_at", "timezone", "display", "error", "next_step")


def schedule_step(argv):
    """view [last error] [context] | when <when> | resolve <when> <date> <time> <time zone>

    next_step is "ask" after view; "date" after when, if a date and time must be asked;
    "done" after a valid answer; and "error" after an answer that must be asked again
    (error says why).
    """
    import json
    out = {name: "" for name in SCHEDULE_OUTPUTS}
    for name in ("when_options", "dates", "times", "timezones"):
        out[name] = "[]"
    args = list(argv) + [""] * 6
    try:
        if args[0] == "view":
            view = schedule_view(error=args[1].strip(), context=args[2].strip())
            out.update(when_options=json.dumps(view["when"]), dates=json.dumps(view["dates"]),
                       times=json.dumps(view["times"]), timezones=json.dumps(view["timezones"]),
                       title=view["title"], body=view["body"], date_body=view["date_body"], next_step="ask")
        elif args[0] == "when":
            first = lambda v: (json.loads(v)[0] if v.strip().startswith("[") and json.loads(v) else v).strip()  # noqa: E731
            if first(args[1]) == WHEN_SCHEDULED:
                out["next_step"] = "date"
            else:
                result = schedule_resolve(first(args[1]), "", "", "")
                out.update(implement_at=result["implement_at"], timezone=result["timezone"],
                           display=result["display"], next_step="done")
        elif args[0] == "resolve":
            first = lambda v: (json.loads(v)[0] if v.strip().startswith("[") and json.loads(v) else v).strip()  # noqa: E731
            result = schedule_resolve(first(args[1]), first(args[2]), first(args[3]), first(args[4]))
            out.update(implement_at=result["implement_at"], timezone=result["timezone"],
                       display=result["display"], next_step="done")
        else:
            raise ScheduleError(f"unknown command {args[0]!r}")
    except (ScheduleError, ValueError, IndexError) as exc:
        out.update(error=str(exc), next_step="error")
    return out
