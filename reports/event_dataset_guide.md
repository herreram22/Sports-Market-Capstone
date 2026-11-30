# In-game event dataset: Polymarket prices around goals, red cards and VAR

This guide covers the `rebuild-event-dataset` branch: what the dataset is, where every number in it comes from, how to rebuild it, what we checked, and where it can still be wrong. It's written so you can use the data without reading the code. When you want the code, each script also has a summary at the top.

## The short version

For every top-five-league match that Polymarket listed and FotMob covers, we have:

- the home, draw and away win prices once a minute, from 30 minutes before kickoff to 150 minutes after
- every goal, card, VAR decision, missed penalty and substitution, placed in real UTC time
- a minute-by-minute table joining the two, and a per-event table with prices at fixed offsets around each event

| | Count |
|---|---|
| Polymarket fixtures in `fixtures.csv` | 2,303 |
| Linked to a FotMob match | 2,296 |
| Games with all three price series | 2,296 |
| Minute prices | 1,208,991 |
| Events extracted | 37,602 |
| Major events in the event view | 7,496 |
| Goals with fresh prices and no other major event nearby | 4,085 |
| Red cards, same filter | 275 |

The leagues are the Premier League, La Liga, Serie A, Bundesliga and Ligue 1.

It's built to support both directions the group discussed:

1. **Over/underreaction:** after a goal or red card, does the price overshoot and come back, or keep drifting? Use `event_view.csv`.
2. **Event detection or prediction:** do price moves line up with, or come before, events? Use `match_minutes.csv.gz`.

## The pipeline

```
fixtures.csv (teammate's pipeline)
   │
   ▼
Step 1   build_fixture_links.py          Polymarket game  ->  FotMob match
Step 1b  download_fotmob_match_details.py  FotMob match details JSON, cached
   │
   ▼
Step 2   build_match_events.py           events + UTC time windows, half times
   │
Step 3   build_match_prices.py           home/draw/away prices, 1 per minute
   │
   ▼
Step 4   build_match_minutes.py          one row per game-minute
   │
   ▼
Step 5   build_event_view.py             one row per major event
```

| Step | Script | Main output | Committed? |
|---|---|---|---|
| 1 | `build_fixture_links.py` (uses `soccer_fixture_matching.py`) | `fixture_links.csv`, `fotmob_team_matches.csv` | yes |
| 1b | `download_fotmob_match_details.py` | `data/raw/fotmob_match_details/*.json`, `fotmob_match_details_manifest.csv` | manifest only |
| 2 | `build_match_events.py` | `match_events.csv`, `match_clock.csv` | yes |
| 3 | `build_match_prices.py` | `match_prices.csv.gz`, `match_prices_coverage.csv` | coverage only |
| 4 | `build_match_minutes.py` | `match_minutes.csv.gz` | no (rebuild it) |
| 5 | `build_event_view.py` | `event_view.csv` | yes |

All outputs go to `data/processed/`. Anything ending in `.gz`, raw API caches under `data/raw/`, and `logs_*.txt` are gitignored because they're large and can be rebuilt. `event_view.csv` is committed so the group can start analysing without running the hour-long price download.

Our new scripts only read from the teammate's code; no existing file was changed. The functions we reuse are listed under "Code we reuse" near the end.

## Rebuilding it

From the project root, with a virtual environment that has `pandas>=2.2`, `requests` and `numpy` (pandas 2 is required for the nanosecond timestamp handling):

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python scripts/build_fixture_links.py
caffeinate -i python -u scripts/download_fotmob_match_details.py
python scripts/build_match_events.py
caffeinate -i python -u scripts/build_match_prices.py 2>&1 | tee logs_step3.txt
python scripts/build_match_minutes.py
python scripts/build_event_view.py
```

Notes:

- `caffeinate -i` (Mac only) keeps the laptop awake for the long downloads. `-u` makes progress lines print immediately when piped through `tee`.
- Every API response is cached under `data/raw/`. If a download stops (wifi drops, laptop sleeps), run the same command again and it picks up where it left off.
- The two download steps are the slow ones. From an empty cache the price step took a little over an hour for all 2,296 games. With a warm cache, every step runs in seconds to a few minutes.
- `build_match_prices.py --limit 5` and `download_fotmob_match_details.py --limit 20` run a small test first.
- `similarity_market_matches.csv` was produced by a one-off check, not by a script. It's committed as the record of the name pairs we verified by hand (see Step 3).

## Step 1: linking each Polymarket game to FotMob

**Why:** Polymarket knows prices and FotMob knows what happened in the match. Nothing in either source links them, so we have to match on team names and kickoff time.

**Input:** `fixtures.csv`, built by the teammate's `validate_pipeline.py`. One row per Polymarket match event, with its own team names and kickoff.

**How a match is found** (`soccer_fixture_matching.py`):

1. Each team name is cleaned with the teammate's `normalize_team` (lowercase, accents and words like "FC" removed).
2. Each team is resolved on its own against that league-season's FotMob team list: an exact cleaned name first, then the hand-made crosswalk in `data/reference/team_name_crosswalk.csv`, then text similarity. A similarity match needs a score of at least 0.85 **and** must beat the second-best FotMob team by at least 0.15, so a name can't land on a club that merely looks similar.
3. The FotMob game must have exactly that home team and that away team (order matters) and kick off within 3 hours of Polymarket's time.
4. If nothing is within 3 hours, but that home/away pair only plays once in the season and FotMob says the game finished, we take it and mark it `rescheduled`. This catches postponed games.
5. If Polymarket listed the same game twice (an old listing left over after a reschedule), the duplicate is marked `stale_listing` and dropped, so no FotMob match is counted twice.

The crosswalk has three entries: FC Internazionale Milano to Inter, RCD Espanyol de Barcelona to Espanyol, and Stade Rennais FC 1901 to Rennes.

**Result:** 2,296 of 2,303 fixtures linked, 12 of them through the rescheduled rule. The other 7 are stale or ambiguous listings, or have no FotMob match.

**Key output:** `fixture_links.csv`, the table every later step reads. Its `fotmob_kickoff_utc` follows postponements, so it's the kickoff we use everywhere downstream instead of Polymarket's original listing time. `fotmob_team_matches.csv` lists every team name and what it resolved to; every team was checked by eye.

**Step 1b** downloads FotMob's match details for every linked game (one JSON per match, cached, 0.3 s pause between real downloads, errors recorded without stopping). All 2,296 downloaded.

## Step 2: events and match clock

**Why:** we need every in-game event with a real-world time, so it can be lined up with prices.

**What FotMob gives us:** each event has a match minute ("63'", with added time like "45+3'"), but never a clock time. Separately, the match header has the real start and end time of each half, in the stadium's local time with seconds.

**How events become UTC times** (`build_match_events.py`):

1. The local-time offset is inferred from FotMob's UTC kickoff (the teammate's `infer_offset`), and the half start and end times are converted to UTC. These go to `match_clock.csv`.
2. An event in minute *m* of the first half is given the window *half start + (m − 1)* to *half start + m*. Second-half minutes count from 45. Stored as `event_utc_lower` and `event_utc_upper`.
3. Football's clock never stops (stoppages are added at the end), so match minute really does track elapsed real time. That's what makes this conversion valid.

**Event types:** goals are split into `goal`, `penalty_goal` and `own_goal`; cards into `yellow_card`, `red_card` and `second_yellow_red`; VAR decisions into `var_goal_disallowed`, `var_penalty_cancelled`, `var_red_card_overturned`, `var_yellow_card_removed`, `var_penalty_retake` and `var_unknown`; plus `missed_penalty` and `substitution`. Each event also has the running score before and after, and the side it counts for. For goals, the side comes from the score change, so an own goal counts for the team that benefits.

**Result:** 37,602 events, with no unrecognised types left.

| Event | Count |
|---|---|
| Goals (5,747 open play + 541 penalties + 189 own goals) | 6,477 |
| Red cards / second yellows | 321 / 156 |
| VAR: goal disallowed / penalty cancelled / yellow removed / red overturned / retake / unknown | 298 / 76 / 63 / 10 / 6 / 1 |
| Missed penalties | 165 |
| Yellow cards | 9,123 |
| Substitutions | 20,906 |

**Problems found and fixed along the way:**

- **VAR was invisible** in the proof of concept because FotMob stores it under an uppercase `"VAR"` key. Fixed, and the decision types were mapped from real examples. Three of them only appeared in the full run, not the first sample.
- **Penalties were detected with a loose "pen" text match**, which also caught other things. Now detected from FotMob's goal description and shot situation fields.
- **79 events in very long first halves had no window**, because the teammate's `get_goal_bounds` rejects a second half that starts more than 75 minutes after the first half. We checked those games: the first halves really were long (big stoppages), so `recover_long_first_halves` anchors the second half on the recorded break instead. Those events are marked `timing_quality = second_half_from_checked_break`.
- **43 events in 3 games still have no window.** FotMob's clock for those games is a placeholder, so there's nothing reliable to anchor on. They're left blank on purpose, and those games show up as `period = unknown` later.

## Step 3: prices

**Why:** the market's view of each outcome, minute by minute, across the whole match.

**How it works** (`build_match_prices.py`):

1. For each linked game, find the Polymarket event and its three yes/no markets ("Will X win?", "Will X vs. Y end in a draw?", "Will Y win?"). The price of the Yes token is the probability.
2. Confirm that Polymarket's two APIs (Gamma and the CLOB) agree on which token is Yes, using the teammate's `market_orientation` and `compare_token_orientation`. No price is used without this check.
3. Download the 1-minute price history (`fidelity=1`) from 30 minutes before to 150 minutes after `fotmob_kickoff_utc`.

The teammate's opening-goal study did the same for one market over the first half. This does all three markets over the whole match.

**The naming fix:** the teammate's `result_markets_by_outcome` only accepts a "Will X win?" market when X exactly matches the fixture's team name. Polymarket often shortens names ("Alaves" for "Deportivo Alavés", "Real Sociedad" for "Real Sociedad de Fútbol"), so some games came back with a missing market. We didn't change their function. Instead `fill_missing_win_markets` takes a second pass over the missing home/away markets and compares X with **only that game's two teams**, using the same 0.85 / 0.15 similarity rule as Step 1. With only two candidates it can't pick the wrong club. "Wolves" has nothing in common with "Wolverhampton Wanderers" as text, so it's handled by a one-line alias table, `MARKET_TEAM_ALIASES`.

The coverage file records how each market was found in `market_match`: `matched` (exact) or `matched_by_similarity`. 329 outcomes used the fallback, covering 24 distinct name pairs, and every pair was checked by eye (`similarity_market_matches.csv`).

**Result:** all 2,296 games have all three outcomes (6,888 price series, 1,208,991 prices). No token check failed and no price history came back empty.

**Gaps in Polymarket's data:** a normal series has a price every minute. Some don't.

- 176 games have at least one gap longer than 3 minutes, and 63% of those gaps start during play.
- The big gaps (over 5 minutes) are Polymarket outages, not quiet markets: 185 of 191 hit all three markets of a game at once, and 186 of 187 happened at the same moment as gaps in other games. They're concentrated on a few weekends (24, 25 and 31 October 2026), with up to 11 games going blank together.
- That's the better kind of missing data. An outage doesn't know a goal is coming, so events lost to outages are lost at random, which shrinks the sample without biasing reaction estimates.
- The smaller 3 to 5 minute gaps are most likely minutes where nobody traded.
- Overall, 1.8% of minutes have a price more than 3 minutes old. Every row carries `minutes_since_last_price`, so stale prices are always visible.

## Step 4: the minute table

**Why:** one table where prices, match state and events share the same clock. Both research directions can be run from it.

**Shape:** 180 rows per game (30 minutes before kickoff to 150 after), 413,280 rows in total.

| Column(s) | Meaning |
|---|---|
| `minute_start_utc`, `minute_end_utc`, `minutes_from_kickoff` | which minute of real time the row covers |
| `p_home`, `p_draw`, `p_away` | last price at or before the **end** of the minute |
| `minutes_since_last_price` | age of the oldest of those three prices |
| `period`, `match_minute` | pre_match / first_half / half_time / second_half / post_match / unknown, and the football minute (46+ in the second half) |
| `score_home`, `score_away`, `reds_home`, `reds_away` | state at the **start** of the minute |
| `n_<event>_<side>` | how many of each event happened **during** the minute (goal, red, missed_penalty, var_goal_disallowed, var_penalty_cancelled, var_red_overturned, yellow, substitution) |
| `minutes_since_major_event`, `minutes_to_next_major_event` | distance to the nearest goal, red, missed penalty or VAR reversal (0 = this minute) |

**The rules that make it work:**

- **An event belongs to the minute that contains the middle of its UTC window.** The same rule is used for the score, the red-card count, the event counts and the event view, so they can't disagree.
- **State is taken from the start of the minute and price from the end.** A goal in minute *t* shows up in `n_goal_*` at *t*, in the score from *t + 1*, and in the price somewhere around *t*. The "before" and "after" are never mixed in one row.
- **Prices use `merge_asof` looking backward only**, so a row can never see a price from later in time.
- **Red cards use a running count that never drops below zero.** FotMob usually deletes a red card when VAR overturns it and keeps only the overturn row (9 of the 10 overturns have no earlier red). A plain subtraction would have let those orphan overturns cancel a later, real red card.
- **Every timestamp is forced to nanosecond precision.** The proof of concept had a bug where two tables stored times at different precisions (microseconds and nanoseconds) and merges silently failed. That can't happen now.

**Checks:**

| Check | Result |
|---|---|
| Rows | 413,280 = 2,296 × 180 |
| Final score at the last row vs FotMob's final score | 2,293 of 2,296 match. The 3 that don't are the placeholder-clock games. |
| Red cards at full time | 476 = 477 minus the one genuine overturn, none negative |
| Half lengths | median 48 (first half) and 51 (second); 5 of 4,586 halves over 60 minutes, which look like real long stoppages |
| `period = unknown` | 540 rows = the 3 placeholder-clock games |
| Goals / reds counted | 6,471 of 6,477 / 477 of 477 (the missing 6 goals are in the 3 placeholder games) |

## Step 5: the event view

**Why:** the over/underreaction analysis wants one row per event with the price path around it. This is that table.

**One row per major event:** goals (all three kinds), red cards and second yellows, missed penalties, VAR goal disallowed, VAR penalty cancelled, and VAR red overturned. That's 7,496 events in 2,190 games. The other 106 games had no major event.

**Columns:** the event's details from Step 2 (type, side, team, player, score before and after), where it sits (`minutes_from_kickoff`, `period`, `match_minute`), then for each offset *h* in −2, +1, +5, +10 and +15 minutes:

- `p_home_<h>`, `p_draw_<h>`, `p_away_<h>`: prices at that offset (named `m2`, `p1`, `p5`, `p10`, `p15`)
- `p_team_<h>`: the win price of the team the event belongs to, so every goal reads the same way regardless of side
- `price_age_<h>`: how old that price is

**Filters:**

- `fresh_window`: every price from −2 to +15 is at most 3 minutes old, and the game's clock is known
- `clean_window`: no other major event within 2 minutes before or 15 minutes after. A goal followed by a red card 10 minutes later isn't clean, because the +15 price mixes both.
- `minutes_since_other_major` and `minutes_to_other_major` keep the actual distances, so a different rule can be applied in analysis.

| Event | Total | Fresh | Clean | Both (usable) |
|---|---|---|---|---|
| Goal | 6,471 | 6,370 | 4,148 | 4,085 |
| Red | 477 | 471 | 276 | 275 |
| Missed penalty | 165 | 163 | 101 | 100 |
| VAR goal disallowed | 298 | 294 | 184 | 183 |
| VAR penalty cancelled | 75 | 75 | 52 | 52 |
| VAR red overturned | 10 | 9 | 5 | 5 |

Freshness costs very little. Most of the drop comes from the clean filter, because goals cluster: equalisers, goals followed by VAR checks, late flurries.

**Sanity check:** across the 4,085 usable goals, the scoring team's average win price goes 0.433 (−2) → 0.616 (+1) → 0.642 (+5) → 0.646 (+10) → 0.649 (+15). The jump lands where it should.

## How events and prices line up in time

This is the most important limitation to understand before drawing conclusions.

- **Price times are exact.** Polymarket stamps each price with a time in seconds. We get roughly one price per minute, usually recorded about 9 seconds into the minute.
- **Event times are approximate.** FotMob only gives the minute. After converting to UTC, an event's real time is accurate to about ±2 minutes. That's the sum of the 60-second width of a minute, possible rounding in how FotMob logs minutes, small errors in the recorded half start times, and logging delays. The ±2 figure comes from comparing computed goal times with the minute the market price jumped, across many goals.

What that means in practice:

- An event may really belong one or two rows before or after where we placed it.
- That's why "before" is measured at **−2**, not −1. The minute just before may already contain the event.
- Reactions measured over 5 to 15 minutes are barely affected by a 1 to 2 minute timing error.
- **Moves at −1 can't be trusted as "before the event".** Any study of price moves before goals (the prediction idea) should start at −3 or earlier, or use `minutes_to_next_major_event` to leave out rows close to events.
- We can't measure how many **seconds** the market takes to react. That would need second-level event times (a live feed, or recording matches ourselves) together with Polymarket trade-level data. A possibility for next semester.

## What we know is solid

- Every linked game's team names were checked by eye, and every one of the 24 name pairs used by the market fallback.
- Every price comes from a market whose Yes token was confirmed on two Polymarket APIs.
- The final score rebuilt from events matches FotMob in 2,293 of 2,296 games.
- Event counts carry through from Step 2 to Step 5 with nothing lost except the 3 placeholder-clock games.
- Goal timing was validated against market reactions (within about 2 minutes).
- The rules are consistent across files: the same midpoint rule, kickoff, window and freshness threshold everywhere.

## Where it can still be wrong

| Risk | Size | How to handle it |
|---|---|---|
| Event timing off by up to ~2 minutes | every event | measure from −2 and over 5 to 15 minutes; don't interpret −1 |
| Polymarket outage windows | 1.8% of minutes; ~1.6% of goals | filter on `fresh_window` or `minutes_since_last_price` |
| Post-goal drift caused by the clock, not the market | affects every "underreaction" result | see "Before analysing" below |
| `clean_window` only looks 2 minutes back | goals after recent goals count as clean | tighten with `minutes_since_other_major` |
| 3 games with placeholder clocks | 3 games, 43 events | excluded through `period = unknown` |
| A few very long halves | 5 of 4,586 | checked; look real, kept |
| VAR: FotMob may log decisions inconsistently | 1 `var_unknown`; red overturns handled by the running count | small; check by hand if a result depends on VAR |
| New team names in future seasons | any new club or relisting | rerun and check `fotmob_team_matches.csv`, `similarity_market_matches` pairs, and the `missing_result_contract` count; add crosswalk or alias entries |
| Old Polymarket seasons | not usable | earlier seasons had almost no trading volume (the 2023 event we checked had $104 in total volume) |

## Before analysing

1. **Use a time-decay baseline before calling anything underreaction.** A team that's leading becomes more likely to win simply because time passes, even if nothing happens. Some or all of the +0.03 drift from +1 to +15 after goals may be that. Compare post-goal drift with how much the price drifts over 15 minutes in minutes with no events, at the same score and stage of the match.
2. **Default filters:** `fresh_window & clean_window` for the event view; `period != "unknown"` for the minute table.
3. **Don't use the −1 or +0 minute** as a clean before or after price.
4. Prices are probabilities from separate yes/no markets, so `p_home + p_draw + p_away` is close to 1 but not exactly 1 (we saw about 0.98 to 1.05). Normalise if a method needs them to sum to 1.

## What's not in the dataset

- Competitions beyond the five leagues (Champions League, cups, other leagues). Planned for next semester.
- Seasons before Polymarket's soccer markets had real volume.
- Second-level timing, order books, trade sizes or volume. Prices only.
- Events beyond the FotMob feed: no shots, xG, possession or injuries other than as substitution details.
- Extra time and penalty shootouts. Shootout events are skipped, and league matches don't have extra time anyway.
- Any analysis. This branch builds the data and runs sanity checks only.

## Changes from the earlier process

| Earlier | Now | Why |
|---|---|---|
| Fixture matching with one loose similarity threshold on the whole pair | each team resolved separately (exact, crosswalk, then ≥0.85 with a 0.15 margin), then exact ordered pair within 3 hours | stops clubs with similar names being confused |
| Postponed games dropped | `rescheduled` rule plus stale-listing removal | recovered 12 games (2,284 → 2,296) |
| VAR not detected | uppercase `"VAR"` key, six decision types | about 450 VAR decisions recovered |
| Penalty found by text match | from FotMob's goal description and shot fields | fewer false positives |
| Long first halves had no event times | `recover_long_first_halves` after checking those games | 79 events recovered |
| One market (scoring team) over the first half | all three markets over the whole match | supports both research directions |
| Exact market-name matching only | similarity fallback against the game's two teams, plus a Wolves alias | 329 outcomes recovered; every game complete |
| Timestamps at mixed precision | everything forced to nanoseconds | fixed a silent merge bug |
| Binary "event happened" labels | event counts, distances to events and price age as numbers | thresholds can be chosen in analysis |

## Code we reuse (unchanged)

- `validate_pipeline.py`: `normalize_team`, the cached and rate-limited `API` class, `market_orientation`, `compare_token_orientation`, `draw_market_reasons`
- `soccer_goal_response_pilot.py`: `fetch_match_details`, `embedded_polymarket_event`, `result_markets_by_outcome`
- `build_soccer_goal_event_study_data.py`: `infer_offset`, `_anchor_datetime`, `get_goal_bounds`, `read_cached_season`, `fixture_season`

## Ideas for next semester

- Time-decay baseline, then the over/underreaction study on `event_view.csv`
- Price paths for red cards and VAR reversals, which are rarer but often bigger surprises than goals
- Detection baseline: can a sharp minute-level move flag a goal? (Mind the ±2 minute timing.)
- More competitions, using the same pipeline (the crosswalk and alias table are where new names go)
- Second-level timing: a live event feed or self-recorded matches, plus Polymarket trade data or a live order-book recorder
