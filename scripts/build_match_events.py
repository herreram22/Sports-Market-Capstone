"""Step 2: turn each FotMob match file into clean event rows and a match clock.

What it does
    For every linked, finished game in fixture_links.csv, reads the FotMob
    match file downloaded by download_fotmob_match_details.py and pulls out
    every in-play event: goals (including penalties and own goals), yellow
    cards, red cards, second yellows, substitutions, missed penalties and VAR
    decisions (goal disallowed, penalty cancelled, red card overturned,
    yellow card removed, penalty retake). Markers that describe the match
    state rather than play (Half, AddedTime, Comment) are dropped. Anything
    FotMob sends that we don't recognise is kept as "other:<type>" so it can
    be spotted and added.

    For each event it records which team it concerns, the half, the minute
    and stoppage time, and the score before and after it. For goals the side
    comes from the change in score, so an own goal counts for the team that
    benefits.

How events get real-world times
    FotMob only gives the match minute (e.g. 67'), never a clock time. It
    does record when each half actually started, in local stadium time. The
    script converts those half start times to UTC (the offset is inferred by
    comparing FotMob's first-half start with the scheduled kickoff from
    fixture_links.csv), then places each event in a one-minute UTC window:
    the start of its half plus (minute - 1) to (minute), counting the second
    half from 45'. Stoppage time is added on, so 90+3 is 48 to 49 minutes
    after the second half started. The timing logic is the existing
    infer_offset and get_goal_bounds from build_soccer_goal_event_study_data.py,
    which also reject half start times that don't add up. Second halves
    rejected only because a long first half pushed the restart past 75
    minutes are rebuilt when the half-time break itself is normal
    (recover_long_first_halves). Events whose window can't be built are kept
    with a blank window and a reason in timing_quality. Checked against real
    prices, these windows land within about two minutes of the market's
    reaction.

Outputs
    data/processed/match_events.csv   one row per event: ids, teams, event
        type and detail, side, team, player, half, minute, stoppage, score
        before and after, UTC window, timing quality, and FotMob's raw
        type/card/event id for tracing back to the source file.
    data/processed/match_clock.csv    one row per game: the UTC start and end
        of each half, the inferred offset, how it was found, and FotMob's
        final score and finished flag.

Games whose match file hasn't been downloaded yet are counted and skipped,
so this can be rerun at any time. It only reads files from disk (no API calls).

    python scripts/build_match_events.py
"""
from __future__ import annotations

import json
from typing import Any

import pandas as pd

if __package__:
    from . import build_soccer_goal_event_study_data as builder
    from . import soccer_goal_response_pilot as pilot
else:
    import build_soccer_goal_event_study_data as builder
    import soccer_goal_response_pilot as pilot

PROCESSED = pilot.ROOT / "data" / "processed"
LINKS_PATH = PROCESSED / "fixture_links.csv"
DETAILS_DIR = pilot.RAW / "fotmob_match_details"
EVENTS_PATH = PROCESSED / "match_events.csv"
CLOCK_PATH = PROCESSED / "match_clock.csv"

# FotMob rows that mark the state of the match rather than something that happened in play.
NON_PLAY_TYPES = {"half", "addedtime", "halftime", "fulltime", "comment"}

# FotMob's VAR decision keys, mapped to our event types.
# The last three were found in the full run (2,296 games), not in the first sample.
VAR_DECISIONS = {
    "var_goal_cancelled": "var_goal_disallowed",
    "var_penalty_cancelled": "var_penalty_cancelled",
    "var_red_card_removed": "var_red_card_overturned",
    "var_yellow_card_removed": "var_yellow_card_removed",   # rescinded, or replaced by a red (the red is its own row)
    "var_penalty_miss_retake": "var_penalty_retake",         # missed penalty ordered retaken
    "unknown": "var_unknown",                                # VAR event with no decision key
}


def _var_keys(event: dict[str, Any]) -> list[str]:
    """FotMob's VAR decision keys, e.g. ['var_goal_cancelled', 'offside']."""
    keys = ((event.get("VAR") or {}).get("decision") or {}).get("key") or []
    return [str(k) for k in keys] if isinstance(keys, list) else [str(keys)]


def classify_event(event: dict[str, Any]) -> str | None:
    """Our event type for one raw FotMob event, or None for a non-play marker.

    Unknown types come back as 'other:<type>' instead of being dropped, so they
    show up in the inventory and can be added.
    """
    raw_type = str(event.get("type") or "").casefold()
    if raw_type in NON_PLAY_TYPES:
        return None
    if raw_type == "goal":
        shot = event.get("shotmapEvent") or {}
        if event.get("ownGoal") is True or shot.get("isOwnGoal") is True or event.get("goalDescriptionKey") == "owngoal":
            return "own_goal"
        if event.get("goalDescriptionKey") == "penalty" or shot.get("situation") == "Penalty":
            return "penalty_goal"
        return "goal"
    if raw_type == "card":
        card = str(event.get("card") or "").casefold()
        return {"yellow": "yellow_card", "red": "red_card", "yellowred": "second_yellow_red"}.get(card, f"card:{card}")
    if raw_type == "substitution":
        return "substitution"
    if raw_type == "missedpenalty":
        return "missed_penalty"
    if raw_type == "var":
        if (event.get("VAR") or {}).get("pendingDecision"):
            return "var_pending"
        keys = _var_keys(event)
        first = keys[0] if keys else "unknown"
        return VAR_DECISIONS.get(first, f"var:{first}")
    return f"other:{raw_type or 'unknown'}"


def event_detail(event: dict[str, Any]) -> str | None:
    """A short qualifier: goal type, card reason, VAR reason, missed penalty outcome."""
    raw_type = str(event.get("type") or "").casefold()
    if raw_type == "goal":
        return event.get("goalDescriptionKey") or None
    if raw_type == "card":
        return (event.get("cardReason") or {}).get("localizedKey") or None
    if raw_type == "var":
        return ";".join(_var_keys(event)[1:]) or None
    if raw_type == "missedpenalty":
        return (event.get("missedPenaltyOutcome") or {}).get("localizedKey") or None
    if raw_type == "substitution":
        return "injury" if event.get("injuredPlayerOut") else None
    return None


PERIOD_ORDER = {"FirstHalf": 1, "SecondHalf": 2, "FirstExtraHalf": 3, "SecondExtraHalf": 4}
SCORING_TYPES = {"goal", "penalty_goal", "own_goal"}


def _minute(event: dict[str, Any]) -> tuple[int | None, int]:
    """(match minute, stoppage minutes). '90+2' comes back as (90, 2)."""
    try:
        minute = int(event.get("time"))
    except (TypeError, ValueError):
        return None, 0
    try:
        added = int(event.get("overloadTime") or 0)
    except (TypeError, ValueError):
        added = 0
    return minute, added


def _period(event: dict[str, Any], minute: int | None) -> tuple[str | None, bool]:
    """Which half, and whether we had to infer it from the minute."""
    shot_period = (event.get("shotmapEvent") or {}).get("period")
    if shot_period in PERIOD_ORDER:
        return shot_period, False
    if minute is None:
        return None, False
    if minute <= 45:
        return "FirstHalf", True
    if minute <= 90:
        return "SecondHalf", True
    return ("FirstExtraHalf" if minute <= 105 else "SecondExtraHalf"), True


def extract_events(details: dict[str, Any]) -> list[dict[str, Any]]:
    """Every in-play event of one match, in order, with side, half and running score."""
    raw = (((details.get("content") or {}).get("matchFacts") or {}).get("events") or {}).get("events") or []
    events = []
    for position, event in enumerate(raw):
        event_type = classify_event(event)
        if event_type is None or event.get("isPenaltyShootoutEvent") is True:
            continue
        minute, added = _minute(event)
        period, inferred = _period(event, minute)
        events.append({"raw": event, "position": position, "event_type": event_type,
                       "event_detail": event_detail(event), "minute": minute, "added_minute": added,
                       "period": period, "period_inferred": inferred})

    events.sort(key=lambda e: (PERIOD_ORDER.get(e["period"], 99), e["minute"] or 999,
                               e["added_minute"], e["position"]))

    home = away = 0
    for e in events:
        raw_event = e["raw"]
        e["side"] = {True: "home", False: "away"}.get(raw_event.get("isHome"))
        e["score_home_before"], e["score_away_before"] = home, away
        if e["event_type"] in SCORING_TYPES:
            new = raw_event.get("newScore")
            if isinstance(new, list) and len(new) == 2:
                new_home, new_away = int(new[0]), int(new[1])
                e["side"] = "home" if new_home > home else "away" if new_away > away else e["side"]
                home, away = new_home, new_away
            elif e["side"] == "home":
                home += 1
            elif e["side"] == "away":
                away += 1
        e["score_home_after"], e["score_away_after"] = home, away
    return events


CLOCK_FIELDS = {
    "first_half_start_utc": "firstHalfStarted",
    "first_half_end_utc": "firstHalfEnded",
    "second_half_start_utc": "secondHalfStarted",
    "second_half_end_utc": "secondHalfEnded",
}


def match_clock(details: dict[str, Any], kickoff_utc: Any) -> dict[str, Any]:
    """UTC start and end of each half, plus how the local-time offset was found."""
    status = (details.get("header") or {}).get("status") or {}
    halfs = status.get("halfs") or {}
    offset, offset_status = builder.infer_offset(halfs, kickoff_utc, status.get("utcTime"))
    clock = {"offset_minutes": offset, "clock_quality": offset_status,
             "fotmob_finished": status.get("finished"), "fotmob_score": status.get("scoreStr")}
    for column, field in CLOCK_FIELDS.items():
        stamp, _, _ = builder._anchor_datetime(halfs.get(field), offset_minutes=offset)
        clock[column] = stamp.isoformat() if stamp else None
    return clock


def add_utc_windows(events: list[dict[str, Any]], details: dict[str, Any], offset: int | None) -> None:
    """Give each event a one-minute UTC window from its half's real start time."""
    halfs = ((details.get("header") or {}).get("status") or {}).get("halfs") or {}
    for e in events:
        lower, upper, _, _, quality, _ = builder.get_goal_bounds(
            e["period"], e["minute"], e["added_minute"], halfs, offset, None)
        e["event_utc_lower"] = lower.isoformat() if lower else None
        e["event_utc_upper"] = upper.isoformat() if upper else None
        e["timing_quality"] = quality


MAX_HALF_TIME_MINUTES = 35
MAX_FIRST_HALF_MINUTES = 90


def recover_long_first_halves(events: list[dict[str, Any]], clock: dict[str, Any]) -> None:
    """Rebuild second-half windows that were rejected only because the first half ran long.

    get_goal_bounds rejects a second-half start more than 75 minutes after kick-off.
    In real games that happens when the first half has a lot of stoppage time
    (Barcelona vs Celta, April 2026: a 67-minute first half). If the half-time break
    itself is normal (0-35 minutes) and the first half lasted 45-90 minutes, the
    second-half start is trusted and the windows are built from it.
    """
    needed = ("first_half_start_utc", "first_half_end_utc", "second_half_start_utc")
    if not all(clock.get(k) for k in needed):
        return
    first_start, first_end, second_start = (pd.Timestamp(clock[k]) for k in needed)
    first_half = (first_end - first_start).total_seconds() / 60
    half_time = (second_start - first_end).total_seconds() / 60
    if not (45 <= first_half <= MAX_FIRST_HALF_MINUTES and 0 <= half_time <= MAX_HALF_TIME_MINUTES):
        return
    for e in events:
        if e["timing_quality"] != "second_half_anchor_conflicts_with_first_half_start" or e["minute"] is None:
            continue
        elapsed = e["minute"] + e["added_minute"] - 45
        if elapsed < 1:
            continue
        e["event_utc_lower"] = (second_start + pd.Timedelta(minutes=elapsed - 1)).isoformat()
        e["event_utc_upper"] = (second_start + pd.Timedelta(minutes=elapsed)).isoformat()
        e["timing_quality"] = "second_half_from_checked_break"


EVENT_COLUMNS = [
    "fixture_id", "fotmob_match_id", "league", "season", "home_team", "away_team",
    "event_order", "event_type", "event_detail", "side", "team", "player",
    "period", "period_inferred", "minute", "added_minute",
    "score_home_before", "score_away_before", "score_home_after", "score_away_after",
    "event_utc_lower", "event_utc_upper", "timing_quality",
    "raw_type", "raw_card", "fotmob_event_id",
]


def event_rows(link: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten one match's events into table rows."""
    rows = []
    for order, e in enumerate(events, start=1):
        raw = e["raw"]
        swap = [s.get("name") for s in raw.get("swap") or [] if isinstance(s, dict) and s.get("name")]
        player = " -> ".join(swap) if swap else (raw.get("player") or {}).get("name")
        team = link["home_team"] if e["side"] == "home" else link["away_team"] if e["side"] == "away" else None
        rows.append({
            "fixture_id": link["fixture_id"], "fotmob_match_id": link["fotmob_match_id"],
            "league": link["league"], "season": link["season"],
            "home_team": link["home_team"], "away_team": link["away_team"],
            "event_order": order, "event_type": e["event_type"], "event_detail": e["event_detail"],
            "side": e["side"], "team": team, "player": player or None,
            "period": e["period"], "period_inferred": e["period_inferred"],
            "minute": e["minute"], "added_minute": e["added_minute"],
            "score_home_before": e["score_home_before"], "score_away_before": e["score_away_before"],
            "score_home_after": e["score_home_after"], "score_away_after": e["score_away_after"],
            "event_utc_lower": e["event_utc_lower"], "event_utc_upper": e["event_utc_upper"],
            "timing_quality": e["timing_quality"],
            "raw_type": raw.get("type"), "raw_card": raw.get("card"), "fotmob_event_id": raw.get("eventId"),
        })
    return rows


def main() -> None:
    links = pd.read_csv(LINKS_PATH, dtype={"fixture_id": str, "fotmob_match_id": str})
    links = links[links["fotmob_match_id"].notna() & links["fotmob_finished"].eq(True)]
    all_events, clocks, missing = [], [], 0

    for link in links.to_dict("records"):
        path = DETAILS_DIR / f"{link['fotmob_match_id']}.json"
        if not path.exists():
            missing += 1
            continue
        details = json.loads(path.read_text())["payload"]
        clock = match_clock(details, link["fotmob_kickoff_utc"])
        events = extract_events(details)
        add_utc_windows(events, details, clock["offset_minutes"])
        recover_long_first_halves(events, clock)
        all_events.extend(event_rows(link, events))
        clocks.append({"fixture_id": link["fixture_id"], "fotmob_match_id": link["fotmob_match_id"],
                       "fotmob_kickoff_utc": link["fotmob_kickoff_utc"], **clock})

    events_table = pd.DataFrame(all_events, columns=EVENT_COLUMNS)
    events_table.to_csv(EVENTS_PATH, index=False)
    pd.DataFrame(clocks).to_csv(CLOCK_PATH, index=False)

    print(f"{len(clocks):,} matches processed, {missing:,} not downloaded yet")
    print(f"{len(events_table):,} events\n")
    print(events_table["event_type"].value_counts().to_string())
    unknown = events_table[events_table["event_type"].str.startswith(("other:", "card:", "var:"))]
    print(f"\nunrecognised event types: {len(unknown)}")
    no_window = events_table["event_utc_lower"].isna().sum()
    print(f"events without a UTC window: {no_window} ({no_window / max(len(events_table), 1):.1%})")
    print(f"\nwrote {EVENTS_PATH}\nwrote {CLOCK_PATH}")


if __name__ == "__main__":
    main()