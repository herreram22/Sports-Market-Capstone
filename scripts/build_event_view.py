"""Step 5: one row per major event with the prices around it.

What it does
    Takes every goal, red card, missed penalty and VAR reversal from Step 2 and
    looks up the minute table (Step 4) at fixed offsets from the event's minute:
    2 minutes before, and 1, 5, 10 and 15 minutes after. This is the table the
    over/underreaction analysis reads directly: does the price keep moving
    after the first jump (underreaction) or come back (overreaction)?

Columns, beyond the event's own details from Step 2
    minutes_from_kickoff, period, match_minute   where the event's minute sits
    reds_home, reds_away                          red cards at the start of that minute
    p_home_<h>, p_draw_<h>, p_away_<h>            prices at offset h
    p_team_<h>                                    win price of the event's team
                                                  (home or away) at offset h
    price_age_<h>                                 minutes_since_last_price at offset h
        h is m2 (-2), p1 (+1), p5 (+5), p10 (+10), p15 (+15)
    minutes_since_other_major, minutes_to_other_major
                                                  distance to the nearest other major
                                                  event in the same game (0 = same minute)
    fresh_window   every price from -2 to +15 is at most 3 minutes old
    clean_window   no other major event within 2 minutes before or 15 after
    Analysis should normally keep rows with both flags true.

Why -2 and not -1
    Event times are accurate to about +/-2 minutes (see Step 2), so the
    minute just before the event may already contain it. -2 is the earliest
    offset that is reliably before the event.

Output
    data/processed/event_view.csv (small enough to commit, so the group can
    analyse it without rerunning the hour-long price download)

    python scripts/build_event_view.py
"""
from __future__ import annotations

import numpy as np
import pandas as pd

if __package__:
    from . import build_match_minutes as minutes
else:
    import build_match_minutes as minutes

VIEW_PATH = minutes.PROCESSED / "event_view.csv"
HORIZONS = {"m2": -2, "p1": 1, "p5": 5, "p10": 10, "p15": 15}
CLEAN_BEFORE_MINUTES = 2
CLEAN_AFTER_MINUTES = 15

EVENT_COLUMNS = ["fixture_id", "league", "season", "home_team", "away_team", "event_order",
                 "event_type", "group", "side", "team", "player", "event_detail",
                 "score_home_before", "score_away_before", "score_home_after", "score_away_after",
                 "timing_quality"]


def load_minutes() -> pd.DataFrame:
    """The Step 4 table with its minute timestamps back as UTC nanoseconds."""
    grid = pd.read_csv(minutes.MINUTES_PATH, dtype={"fixture_id": str})
    grid["minute_start_utc"] = pd.to_datetime(grid["minute_start_utc"], utc=True).dt.as_unit("ns")
    return grid


def major_events(events: pd.DataFrame) -> pd.DataFrame:
    """Major events with a side and a UTC window, stamped with the minute they fall in."""
    timed = minutes.timed_events(events)
    group_of = {t: g for g, types in minutes.EVENT_GROUPS.items() for t in types}
    timed["group"] = timed["event_type"].map(group_of)
    timed = timed[timed["group"].isin(minutes.MAJOR_GROUPS) & timed["side"].isin(["home", "away"])].copy()
    timed["minute_start_utc"] = timed["event_mid_utc"].dt.floor("min")
    return timed


def place_events(timed: pd.DataFrame, grid: pd.DataFrame) -> pd.DataFrame:
    """Attach each event to its row in the minute table (same rule as Step 4)."""
    where = grid[["fixture_id", "minute_start_utc", "minutes_from_kickoff", "period",
                  "match_minute", "reds_home", "reds_away"]]
    view = timed[EVENT_COLUMNS + ["minute_start_utc"]].merge(
        where, on=["fixture_id", "minute_start_utc"], how="inner")
    return view.drop(columns="minute_start_utc")


def attach_horizons(view: pd.DataFrame, grid: pd.DataFrame) -> pd.DataFrame:
    """Prices and price age at each offset from the event's minute."""
    prices = grid[["fixture_id", "minutes_from_kickoff", "p_home", "p_draw", "p_away",
                   "minutes_since_last_price"]]
    for name, offset in HORIZONS.items():
        shifted = prices.assign(minutes_from_kickoff=prices["minutes_from_kickoff"] - offset)
        shifted = shifted.rename(columns={
            "p_home": f"p_home_{name}", "p_draw": f"p_draw_{name}", "p_away": f"p_away_{name}",
            "minutes_since_last_price": f"price_age_{name}"})
        view = view.merge(shifted, on=["fixture_id", "minutes_from_kickoff"], how="left")
        view[f"p_team_{name}"] = np.where(view["side"].eq("home"),
                                          view[f"p_home_{name}"], view[f"p_away_{name}"])
    return view


def attach_flags(view: pd.DataFrame) -> pd.DataFrame:
    """Distance to the nearest other major event, and the fresh/clean flags."""
    view = view.sort_values(["fixture_id", "minutes_from_kickoff", "event_order"]).reset_index(drop=True)
    minute = view.groupby("fixture_id")["minutes_from_kickoff"]
    view["minutes_since_other_major"] = view["minutes_from_kickoff"] - minute.shift(1)
    view["minutes_to_other_major"] = minute.shift(-1) - view["minutes_from_kickoff"]

    ages = view[[f"price_age_{h}" for h in HORIZONS]]
    view["fresh_window"] = ages.notna().all(axis=1) & ages.le(minutes.FRESH_PRICE_MINUTES).all(axis=1)
    view["clean_window"] = (view["minutes_since_other_major"].isna()
                            | view["minutes_since_other_major"].gt(CLEAN_BEFORE_MINUTES)) & \
                           (view["minutes_to_other_major"].isna()
                            | view["minutes_to_other_major"].gt(CLEAN_AFTER_MINUTES))
    view["fresh_window"] &= view["period"].ne("unknown")
    return view


def build_view() -> pd.DataFrame:
    events, _, _ = minutes.load_inputs()
    grid = load_minutes()
    view = place_events(major_events(events), grid)
    view = attach_horizons(view, grid)
    return attach_flags(view)


def main() -> None:
    view = build_view()
    view.to_csv(VIEW_PATH, index=False)
    usable = view["fresh_window"] & view["clean_window"]
    summary = view.assign(usable=usable).groupby("group").agg(
        total=("group", "size"), fresh=("fresh_window", "sum"),
        clean=("clean_window", "sum"), usable=("usable", "sum"))
    print(f"{len(view):,} major events in {view['fixture_id'].nunique():,} games\n")
    print(summary.reindex(minutes.MAJOR_GROUPS).to_string())

    goals = view[usable & view["group"].eq("goal")]
    path = goals[[f"p_team_{h}" for h in HORIZONS]].mean().round(3)
    print(f"\nsanity check, scoring team's win price around {len(goals):,} usable goals:")
    print(path.to_string())
    print(f"\nwrote {VIEW_PATH}")


if __name__ == "__main__":
    main()