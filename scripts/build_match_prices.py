"""Step 3: home, draw and away prices for every linked game, one point per minute.

What it does
    For each linked, finished game in fixture_links.csv, finds the game's three
    Polymarket full-time result markets ("Will <home> win?", "... end in a
    draw?", "Will <away> win?") and downloads the price of each market's Yes
    token once a minute, from 30 minutes before kickoff to 150 minutes after.
    The price of Yes is the market's probability for that outcome.

    The window is anchored on fotmob_kickoff_utc (the kickoff FotMob reports,
    which follows postponements), not on the original Polymarket listing time,
    so rescheduled games get prices from the day they were actually played.

How it relates to the existing pipeline
    Market lookup and safety checks are the existing project functions, used
    as-is: embedded_polymarket_event and result_markets_by_outcome from
    soccer_goal_response_pilot.py, and market_orientation /
    compare_token_orientation from validate_pipeline.py, which confirm that
    Gamma and the CLOB agree on which token is Yes before any price is used.
    Requests go through validate_pipeline.API, which caches every response
    under data/raw, paces requests and retries on rate limits, so an
    interrupted run is finished by starting it again. The opening-goal
    builder does the same for one market over roughly the first half; this
    script does all three markets over the whole match.

    One addition on top of result_markets_by_outcome: it only accepts a
    "Will X win?" market when X is exactly the fixture's team name, and
    Polymarket often shortens names ("Alaves" for "Deportivo Alavés",
    "Real Sociedad" for "Real Sociedad de Fútbol"). fill_missing_win_markets
    takes a second pass over home/away markets it reported missing and compares
    X with only that game's two teams, using the same similarity rule and
    thresholds as fixture matching. Coverage marks these as
    market_match = matched_by_similarity so they can be checked.

Outputs
    data/processed/match_prices.csv.gz  one row per game, outcome and minute:
        fixture_id, outcome (home/draw/away), observation_timestamp_utc,
        probability. Gzipped because it is about a million rows.
    data/processed/match_prices_coverage.csv  one row per game and outcome:
        market and token ids, how the market was matched (market_match),
        whether the token check passed, how many prices
        came back, first and last timestamp, largest gap, and a status saying
        why if anything is missing.

    python scripts/build_match_prices.py --limit 5    # small test
    python scripts/build_match_prices.py              # everything
"""
from __future__ import annotations

import argparse
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

if __package__:
    from . import soccer_goal_response_pilot as pilot
    from . import validate_pipeline as pipeline
else:
    import soccer_goal_response_pilot as pilot
    import validate_pipeline as pipeline

if __package__:
    from .soccer_fixture_matching import MIN_MARGIN, MIN_SIDE_SIMILARITY, name_similarity
else:
    from soccer_fixture_matching import MIN_MARGIN, MIN_SIDE_SIMILARITY, name_similarity

PROCESSED = pilot.ROOT / "data" / "processed"
LINKS_PATH = PROCESSED / "fixture_links.csv"
FIXTURES_PATH = PROCESSED / "fixtures.csv"
PRICES_PATH = PROCESSED / "match_prices.csv.gz"
COVERAGE_PATH = PROCESSED / "match_prices_coverage.csv"

OUTCOMES = ("home", "draw", "away")
MINUTES_BEFORE_KICKOFF = 30
MINUTES_AFTER_KICKOFF = 150
# Market names too different for similarity to catch. Checked by hand.
MARKET_TEAM_ALIASES = {"Wolves": "Wolverhampton Wanderers FC"}
WIN_QUESTION = re.compile(r"^\s*will\s+(.+?)\s+win(?:\s+on\b|[?.!]|$)", re.IGNORECASE)


def price_window(kickoff_utc: Any) -> tuple[datetime | None, datetime | None]:
    """UTC start and end of the price window around one kickoff."""
    kickoff = pd.to_datetime(kickoff_utc, utc=True, errors="coerce")
    if pd.isna(kickoff):
        return None, None
    kickoff = kickoff.to_pydatetime()
    return (kickoff - timedelta(minutes=MINUTES_BEFORE_KICKOFF),
            kickoff + timedelta(minutes=MINUTES_AFTER_KICKOFF))


def parse_history(history: Any, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
    """Polymarket's [{"t": unix seconds, "p": price}, ...] as sorted (time, price) pairs inside the window."""
    points = []
    for item in history if isinstance(history, list) else []:
        try:
            stamp = datetime.fromtimestamp(float(item["t"]), tz=timezone.utc)
            price = float(item["p"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if start <= stamp <= end and 0 <= price <= 1:
            points.append((stamp, price))
    return sorted(points)


def fetch_outcome(fixture_id: str, outcome: str, market: dict[str, Any] | None, market_status: str,
                  start: datetime, end: datetime, api: pipeline.API) -> tuple[list[dict], dict]:
    """Check one market's Yes token and download its minute-by-minute prices."""
    info: dict[str, Any] = {"outcome": outcome, "status": market_status,
                            "market_match": market_status, "observation_count": 0}
    if market is None:
        return [], info

    orientation = pipeline.market_orientation(market)
    token_id = orientation["yes_token_id"]
    condition = str(market.get("conditionId") or "")
    info.update({"market_id": str(market.get("id") or ""), "condition_id": condition, "yes_token_id": token_id})
    if not token_id or not condition:
        info["status"] = "missing_yes_token_or_condition_id"
        return [], info

    clob_market, _ = api.get("clob_market_details", f"{pipeline.CLOB}/markets/{condition}", {})
    check = pipeline.compare_token_orientation(
        orientation["outcomes"], orientation["tokens"],
        clob_market.get("tokens", []) if isinstance(clob_market, dict) else [])
    info["token_check"] = check["status"]
    if check["status"] != "matched":
        info["status"] = "token_mapping_not_verified"
        return [], info

    payload, _ = api.get(
        "match_clob_prices_history", f"{pipeline.CLOB}/prices-history",
        {"market": token_id, "startTs": int(start.timestamp()), "endTs": int(end.timestamp()), "fidelity": 1})
    points = parse_history(payload.get("history") if isinstance(payload, dict) else None, start, end)
    info["observation_count"] = len(points)
    if not points:
        info["status"] = "empty_price_history"
        return [], info

    gaps = [(b[0] - a[0]).total_seconds() for a, b in zip(points, points[1:])]
    info.update({"status": "prices_available",
                 "first_observation_utc": points[0][0].isoformat(),
                 "last_observation_utc": points[-1][0].isoformat(),
                 "max_gap_seconds": max(gaps) if gaps else None})
    rows = [{"fixture_id": fixture_id, "outcome": outcome,
             "observation_timestamp_utc": stamp.isoformat(), "probability": price}
            for stamp, price in points]
    return rows, info


def fill_missing_win_markets(event: dict[str, Any], game: dict[str, Any],
                             markets: dict[str, dict], statuses: dict[str, str]) -> tuple[dict, dict]:
    """Second pass for home/away markets the exact-name matcher missed.

    Polymarket often shortens names ("Alaves" for "Deportivo Alavés"), so the
    question team is compared with only this game's two teams by similarity.
    Ambiguous outcomes are left alone; only missing ones are retried.
    """
    missing = [s for s in ("home", "away") if statuses.get(s) == "missing_result_contract"]
    if not missing:
        return markets, statuses
    markets, statuses = dict(markets), dict(statuses)
    teams = {s: pipeline.normalize_team(game[f"{s}_team"]) for s in ("home", "away")}
    used = {m.get("conditionId") for m in markets.values()}
    for market in event.get("markets") or []:
        if market.get("conditionId") in used:
            continue
        if not pipeline.market_orientation(market)["orientation_valid"]:
            continue
        found = WIN_QUESTION.match(str(market.get("question") or ""))
        if not found:
            continue
        team = pipeline.normalize_team(MARKET_TEAM_ALIASES.get(found.group(1).strip(), found.group(1)))
        score = {s: name_similarity(team, name) for s, name in teams.items()}
        side = max(score, key=score.get)
        other = "away" if side == "home" else "home"
        if (side in missing and score[side] >= MIN_SIDE_SIMILARITY
                and score[side] - score[other] >= MIN_MARGIN):
            markets[side] = market
            statuses[side] = "matched_by_similarity"
            used.add(market.get("conditionId"))
            missing.remove(side)
    return markets, statuses


def fetch_game(game: dict[str, Any], api: pipeline.API) -> tuple[list[dict], list[dict]]:
    """All three outcomes for one game: (price rows, one coverage row per outcome)."""
    base = {"fixture_id": game["fixture_id"], "league": game.get("league"),
            "home_team": game.get("home_team"), "away_team": game.get("away_team"),
            "fotmob_kickoff_utc": game.get("fotmob_kickoff_utc")}
    start, end = price_window(game.get("fotmob_kickoff_utc"))
    if start is None:
        return [], [{**base, "outcome": o, "status": "kickoff_unavailable"} for o in OUTCOMES]
    base.update({"window_start_utc": start.isoformat(), "window_end_utc": end.isoformat()})

    try:
        event, _, event_status = pilot.embedded_polymarket_event(game, api, refresh=False)
    except Exception as error:
        return [], [{**base, "outcome": o, "status": "event_lookup_failed",
                     "error": f"{type(error).__name__}: {error}"} for o in OUTCOMES]
    if event is None:
        return [], [{**base, "outcome": o, "status": event_status} for o in OUTCOMES]

    markets, statuses = pilot.result_markets_by_outcome(event, game)
    markets, statuses = fill_missing_win_markets(event, game, markets, statuses)
    rows, coverage = [], []
    for outcome in OUTCOMES:
        try:
            outcome_rows, info = fetch_outcome(
                game["fixture_id"], outcome, markets.get(outcome),
                statuses.get(outcome, "missing_result_contract"), start, end, api)
        except Exception as error:
            outcome_rows, info = [], {"outcome": outcome, "status": "price_fetch_failed",
                                      "error": f"{type(error).__name__}: {error}"}
        rows.extend(outcome_rows)
        coverage.append({**base, **info})
    return rows, coverage


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None, help="only the first N games (for testing)")
    args = parser.parse_args()

    links = pd.read_csv(LINKS_PATH, dtype={"fixture_id": str, "fotmob_match_id": str})
    links = links[links["fotmob_match_id"].notna() & links["fotmob_finished"].eq(True)]
    fixtures = pd.read_csv(FIXTURES_PATH, dtype=str, keep_default_na=False)
    games = links[["fixture_id", "fotmob_kickoff_utc"]].merge(fixtures, on="fixture_id", how="left")
    if args.limit:
        games = games.head(args.limit)
    print(f"{len(games):,} games to fetch prices for")

    api = pipeline.API()
    all_rows, all_coverage = [], []
    for number, game in enumerate(games.to_dict("records"), start=1):
        rows, coverage = fetch_game(game, api)
        all_rows.extend(rows)
        all_coverage.extend(coverage)
        if number % 50 == 0 or number == len(games):
            print(f"  {number:,}/{len(games):,} games, {len(all_rows):,} prices")

    pd.DataFrame(all_rows, columns=["fixture_id", "outcome", "observation_timestamp_utc", "probability"]).to_csv(
        PRICES_PATH, index=False)
    coverage = pd.DataFrame(all_coverage)
    coverage.to_csv(COVERAGE_PATH, index=False)

    complete = coverage[coverage["status"].eq("prices_available")].groupby("fixture_id").size().eq(3).sum()
    print(f"\ngames with all three outcomes: {complete:,} of {len(games):,}")
    print(coverage["status"].value_counts().to_string())
    print("\nhow markets were matched:")
    print(coverage["market_match"].value_counts().to_string())
    print(f"\nwrote {PRICES_PATH}\nwrote {COVERAGE_PATH}")


if __name__ == "__main__":
    main()