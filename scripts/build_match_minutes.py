"""Step 4: one row per game-minute joining prices, match state and events.

What it does
    Builds data/processed/match_minutes.csv.gz with 180 rows per game, one for
    each minute from 30 minutes before kickoff to 150 minutes after (the same
    window as the prices). Each row answers three questions about that minute:
    what the market said at the end of it, what the match state was at the
    start of it, and what happened during it.

Columns
    fixture_id, minutes_from_kickoff, minute_start_utc, minute_end_utc
    p_home, p_draw, p_away         last price at or before the end of the minute
    minutes_since_last_price       age of the oldest of those three prices;
                                   large values are Polymarket outage windows
    period, match_minute           pre_match / first_half / half_time /
                                   second_half / post_match / unknown, and the
                                   football-clock minute (46+ in the second half)
    score_home, score_away,        state at the START of the minute
    reds_home, reds_away
    n_<event>_<side>               events during the minute: goal, red,
                                   missed_penalty, var_goal_disallowed,
                                   var_penalty_cancelled, var_red_overturned,
                                   yellow, substitution
    minutes_since_major_event,     distance to the nearest goal, red, missed
    minutes_to_next_major_event    penalty or VAR reversal (0 = this minute)

Timing rules
    An event belongs to the minute containing the midpoint of its Step 2 UTC
    window. Step 2 windows are accurate to about +/-2 minutes, so rows near an
    event (minutes_*_major_event <= 2) are where timing is least certain.
    Prices come from the end of the minute and state from the start, so a
    reaction to an event in minute t shows up between rows t-1 and t+1.
    Red cards use a running count that never drops below zero, because FotMob
    usually deletes a red when VAR overturns it and keeps only the overturn.

Inputs
    match_events.csv and match_clock.csv (Step 2), match_prices.csv.gz (Step 3)

    python scripts/build_match_minutes.py
"""
from __future__ import annotations

import numpy as np
import pandas as pd

if __package__:
    from . import soccer_goal_response_pilot as pilot
else:
    import soccer_goal_response_pilot as pilot

PROCESSED = pilot.ROOT / "data" / "processed"
EVENTS_PATH = PROCESSED / "match_events.csv"
CLOCK_PATH = PROCESSED / "match_clock.csv"
PRICES_PATH = PROCESSED / "match_prices.csv.gz"
MINUTES_PATH = PROCESSED / "match_minutes.csv.gz"

MINUTES_BEFORE_KICKOFF = 30
MINUTES_AFTER_KICKOFF = 150
OUTCOMES = ("home", "draw", "away")
HALF_COLUMNS = ["first_half_start_utc", "first_half_end_utc",
                "second_half_start_utc", "second_half_end_utc"]
RED_TYPES = {"red_card", "second_yellow_red"}
RED_OVERTURNED = "var_red_card_overturned"

# Event types counted per minute, grouped. Goal side is the team the goal counts
# for (Step 2 takes it from the score change), so own goals go to the other team.
EVENT_GROUPS = {
    "goal": {"goal", "penalty_goal", "own_goal"},
    "red": RED_TYPES,
    "missed_penalty": {"missed_penalty"},
    "var_goal_disallowed": {"var_goal_disallowed"},
    "var_penalty_cancelled": {"var_penalty_cancelled"},
    "var_red_overturned": {RED_OVERTURNED},
    "yellow": {"yellow_card"},
    "substitution": {"substitution"},
}
MAJOR_GROUPS = ("goal", "red", "missed_penalty", "var_goal_disallowed",
                "var_penalty_cancelled", "var_red_overturned")
COUNT_COLUMNS = [f"n_{g}_{s}" for g in EVENT_GROUPS for s in ("home", "away")]
FRESH_PRICE_MINUTES = 3

TIME_COLUMNS = {
    "events": ["event_utc_lower", "event_utc_upper"],
    "clock": ["fotmob_kickoff_utc", "first_half_start_utc", "first_half_end_utc",
              "second_half_start_utc", "second_half_end_utc"],
    "prices": ["observation_timestamp_utc"],
}


def load_inputs() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Read the three Step 2/3 outputs with every timestamp as UTC nanoseconds."""
    ids = {"fixture_id": str, "fotmob_match_id": str}
    tables = {
        "events": pd.read_csv(EVENTS_PATH, dtype=ids),
        "clock": pd.read_csv(CLOCK_PATH, dtype=ids),
        "prices": pd.read_csv(PRICES_PATH, dtype=ids),
    }
    for name, columns in TIME_COLUMNS.items():
        for column in columns:
            tables[name][column] = pd.to_datetime(
                tables[name][column], utc=True, errors="coerce").dt.as_unit("ns")
    return tables["events"], tables["clock"], tables["prices"]


def minute_grid(clock: pd.DataFrame) -> pd.DataFrame:
    """Empty skeleton: one row per game and minute, kickoff-30 to kickoff+150."""
    offsets = np.arange(-MINUTES_BEFORE_KICKOFF, MINUTES_AFTER_KICKOFF)
    games = clock[clock["fotmob_kickoff_utc"].notna()]
    kickoff = games["fotmob_kickoff_utc"].dt.floor("min")

    grid = pd.DataFrame({
        "fixture_id": np.repeat(games["fixture_id"].to_numpy(), len(offsets)),
        "minutes_from_kickoff": np.tile(offsets, len(games)),
    })
    grid["minute_start_utc"] = (kickoff.repeat(len(offsets)).reset_index(drop=True)
                                + pd.to_timedelta(grid["minutes_from_kickoff"], unit="min"))
    grid["minute_end_utc"] = grid["minute_start_utc"] + pd.Timedelta(minutes=1)
    return grid


def attach_prices(grid: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """Each market's last price at or before the end of each minute, and how old it is."""
    grid = grid.sort_values("minute_end_utc")
    for outcome in OUTCOMES:
        side = (prices.loc[prices["outcome"] == outcome,
                           ["fixture_id", "observation_timestamp_utc", "probability"]]
                .sort_values("observation_timestamp_utc"))
        grid = pd.merge_asof(grid, side, left_on="minute_end_utc",
                             right_on="observation_timestamp_utc",
                             by="fixture_id", direction="backward")
        grid[f"age_{outcome}"] = (grid["minute_end_utc"]
                                  - grid["observation_timestamp_utc"]).dt.total_seconds() / 60
        grid = grid.rename(columns={"probability": f"p_{outcome}"}).drop(
            columns="observation_timestamp_utc")

    ages = [f"age_{o}" for o in OUTCOMES]
    grid["minutes_since_last_price"] = grid[ages].max(axis=1)
    grid = grid.drop(columns=ages)
    return grid.sort_values(["fixture_id", "minutes_from_kickoff"]).reset_index(drop=True)


def attach_period(grid: pd.DataFrame, clock: pd.DataFrame) -> pd.DataFrame:
    """Which part of the match each minute starts in, and its football-clock minute."""
    grid = grid.merge(clock[["fixture_id", *HALF_COLUMNS]], on="fixture_id", how="left")
    t = grid["minute_start_utc"]
    grid["period"] = np.select(
        [t < grid["first_half_start_utc"],
         t < grid["first_half_end_utc"],
         t < grid["second_half_start_utc"],
         t < grid["second_half_end_utc"]],
        ["pre_match", "first_half", "half_time", "second_half"],
        default="post_match")
    grid.loc[grid[HALF_COLUMNS].isna().any(axis=1), "period"] = "unknown"

    first = (t - grid["first_half_start_utc"]).dt.total_seconds() // 60 + 1
    second = 45 + (t - grid["second_half_start_utc"]).dt.total_seconds() // 60 + 1
    grid["match_minute"] = np.where(grid["period"] == "first_half", first,
                                    np.where(grid["period"] == "second_half", second, np.nan))
    return grid.drop(columns=HALF_COLUMNS)


def timed_events(events: pd.DataFrame) -> pd.DataFrame:
    """Events with a UTC window, stamped at the window's midpoint, in time order."""
    timed = events[events["event_utc_lower"].notna() & events["event_utc_upper"].notna()].copy()
    timed["event_mid_utc"] = (timed["event_utc_lower"]
                              + (timed["event_utc_upper"] - timed["event_utc_lower"]) / 2)
    return timed.sort_values(["event_mid_utc", "event_order"])


def running_reds(changes: pd.Series) -> pd.Series:
    """Running red-card count that never drops below zero at any step.

    FotMob usually deletes a red when VAR overturns it and keeps only the
    overturn, so an overturn with no red before it must not cancel a later red.
    """
    total, counts = 0, []
    for change in changes:
        total = max(total + change, 0)
        counts.append(total)
    return pd.Series(counts, index=changes.index)


def attach_state(grid: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """Score and red cards per side at the start of each minute."""
    timed = timed_events(events)
    grid = grid.sort_values("minute_start_utc")
    asof = dict(left_on="minute_start_utc", right_on="event_mid_utc", by="fixture_id",
                direction="backward", allow_exact_matches=False)

    score = timed.dropna(subset=["score_home_after", "score_away_after"])
    grid = pd.merge_asof(grid, score[["fixture_id", "event_mid_utc",
                                      "score_home_after", "score_away_after"]], **asof)
    grid = grid.rename(columns={"score_home_after": "score_home", "score_away_after": "score_away"})
    grid = grid.drop(columns="event_mid_utc")

    for side in ("home", "away"):
        reds = timed[timed["side"].eq(side)
                     & timed["event_type"].isin(RED_TYPES | {RED_OVERTURNED})].copy()
        reds["change"] = np.where(reds["event_type"].eq(RED_OVERTURNED), -1, 1)
        reds[f"reds_{side}"] = reds.groupby("fixture_id")["change"].transform(running_reds)
        grid = pd.merge_asof(grid, reds[["fixture_id", "event_mid_utc", f"reds_{side}"]], **asof)
        grid = grid.drop(columns="event_mid_utc")

    state = ["score_home", "score_away", "reds_home", "reds_away"]
    grid[state] = grid[state].fillna(0).astype(int)
    return grid.sort_values(["fixture_id", "minutes_from_kickoff"]).reset_index(drop=True)


def attach_event_counts(grid: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """Events per minute by type and side, plus distance to the nearest major event."""
    timed = timed_events(events)
    group_of = {t: g for g, types in EVENT_GROUPS.items() for t in types}
    timed["group"] = timed["event_type"].map(group_of)
    timed = timed[timed["group"].notna() & timed["side"].isin(["home", "away"])].copy()
    timed["minute_start_utc"] = timed["event_mid_utc"].dt.floor("min")
    timed["column"] = "n_" + timed["group"] + "_" + timed["side"]

    counts = (timed.groupby(["fixture_id", "minute_start_utc", "column"]).size()
              .unstack(fill_value=0).reset_index())
    grid = grid.merge(counts, on=["fixture_id", "minute_start_utc"], how="left")
    for column in COUNT_COLUMNS:
        grid[column] = grid[column].fillna(0).astype(int) if column in grid else 0
    grid = grid[[c for c in grid.columns if c not in COUNT_COLUMNS] + COUNT_COLUMNS]

    major = (timed.loc[timed["group"].isin(MAJOR_GROUPS), ["fixture_id", "minute_start_utc"]]
             .drop_duplicates().rename(columns={"minute_start_utc": "major_minute_utc"})
             .sort_values("major_minute_utc"))
    grid = grid.sort_values("minute_start_utc")
    for direction, name in (("backward", "minutes_since_major_event"),
                            ("forward", "minutes_to_next_major_event")):
        grid = pd.merge_asof(grid, major, left_on="minute_start_utc", right_on="major_minute_utc",
                             by="fixture_id", direction=direction)
        grid[name] = (grid["minute_start_utc"] - grid["major_minute_utc"]).abs().dt.total_seconds() / 60
        grid = grid.drop(columns="major_minute_utc")
    return grid.sort_values(["fixture_id", "minutes_from_kickoff"]).reset_index(drop=True)


def build_minutes() -> pd.DataFrame:
    """The whole table, in order: grid, prices, clock, state, events."""
    events, clock, prices = load_inputs()
    grid = minute_grid(clock)
    grid = attach_prices(grid, prices)
    grid = attach_period(grid, clock)
    grid = attach_state(grid, events)
    return attach_event_counts(grid, events)


def usable_counts(grid: pd.DataFrame) -> pd.DataFrame:
    """Major events with a fresh price at the end of the minute before and the minute after."""
    by_game = grid.groupby("fixture_id")["minutes_since_last_price"]
    fresh = (by_game.shift(1).le(FRESH_PRICE_MINUTES)
             & by_game.shift(-1).le(FRESH_PRICE_MINUTES)
             & grid["period"].ne("unknown"))
    rows = []
    for group in MAJOR_GROUPS:
        n = grid[f"n_{group}_home"] + grid[f"n_{group}_away"]
        rows.append({"event": group, "total": int(n.sum()), "fresh_price_around": int(n[fresh].sum())})
    return pd.DataFrame(rows)


def main() -> None:
    grid = build_minutes()
    grid.to_csv(MINUTES_PATH, index=False)
    print(f"{grid['fixture_id'].nunique():,} games, {len(grid):,} rows")
    print(grid["period"].value_counts().to_string())
    print(f"\nrows with a price older than {FRESH_PRICE_MINUTES} min: "
          f"{grid['minutes_since_last_price'].gt(FRESH_PRICE_MINUTES).mean():.1%}")
    print("\nmajor events, and how many have a fresh price just before and after:")
    print(usable_counts(grid).to_string(index=False))
    print(f"\nwrote {MINUTES_PATH}")


if __name__ == "__main__":
    main()