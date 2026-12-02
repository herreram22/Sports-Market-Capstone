# Red card proof of concept

**DS 97 Data Science Capstone · Fall 2026 · Updated December 2, 2026**

## Summary

Known red cards are associated with substantial changes in soccer prediction-market prices. Across 262 eligible dismissals in 243 matches, the dismissed team's win price falls by **8.63 percentage points on average**, while its opponent's rises by **10.43 points**. Declines are largest when the score is tied. The overall negative response survives alternative eligibility rules, price-sum restrictions and removal of an influential fixture.

A comparison of 159 red-card windows with contextually similar windows from the same matches finds an average change of **−8.14 points around red cards**, compared with **−0.16 points in controls**. The paired mean difference is **−7.98 points**, with a match-clustered 95% confidence interval of **[−9.35, −6.62]**. Distributions overlap, so these findings support further research into event reconstruction without demonstrating reliable event detection.

This report summarizes Sections 1–9 of the executed [red-card notebook](../notebooks/red_card_event_study.ipynb). It provides methods, results and limitations for the group and semester-end POC submission. All changes are in **percentage points (pp)**: a price falling from 40% to 30% changes by −10 pp, not −10%.

## Research question and scope

The broader project asks how much of a soccer match can be reconstructed from prediction-market price trajectories. The fall red-card study takes a necessary first step: measure price movements around known dismissals, examine how they vary with match context, and compare them with ordinary recorded gameplay. Both direct reds and second-yellow dismissals are included.

The fall deliverable is an observational event study. It does not train a predictive model, estimate trading profits or claim that red cards cause the full measured price movement. Event reconstruction, broader event types and multivariable modeling remain spring work.

## Data and measurement

Polymarket supplies historical home-win, draw and away-win prices; FotMob supplies events and match clocks. The pipeline covers the Premier League, La Liga, Serie A, Bundesliga and Ligue 1. See the [event dataset guide](event_dataset_guide.md), [event-view builder](../scripts/build_event_view.py), [minute builder](../scripts/build_match_minutes.py) and [event builder](../scripts/build_match_events.py).

| Input or audit | Observations |
|---|---:|
| Event view | 7,496 major events in 2,190 fixtures |
| Minute table | 413,280 rows in 2,296 fixtures |
| Minute rows per fixture | 180, including time outside active play |
| All dismissals | 477 |
| Direct reds / second-yellow dismissals | 321 / 156 |
| Repository fresh / clean flags | 471 / 276 dismissals |
| Both repository flags | 275 dismissals |
| Valid match context | 475 dismissals |
| Invalid score or side records | 0 |
| Dismissals missing a match minute | 2 |

Each event is placed in the minute containing the midpoint of its estimated UTC interval. Minute-table prices are the latest available quotes **at or before the end of the row**; scores and existing reds describe the **start of the row**. Thus the offset labels are relative to an aligned grid, not exact elapsed time from a verified event timestamp. Timing uncertainty of roughly two minutes remains relevant. All event-view prices and price ages at the five offsets were checked against the minute table and agree within numerical tolerance.

Prices are oriented toward the **dismissed team**, its **opponent** and the **draw**, regardless of home/away status. Goal differential is the dismissed team's score minus its opponent's immediately before the event. The three separately quoted binary markets are not forced to sum to one.

The baseline is the −2 grid row. Changes are `100 × (post-event price − baseline price)`, measured at +1, +5, +10 and +15 rows; **+5 is the primary endpoint**. The primary cohort requires valid context, all three endpoint prices present and between zero and one, maximum endpoint quote age of three minutes, no other recorded major event from −2 through the chosen horizon, and the full sampling interval within one active half. Freshness concerns endpoint observations, not continuous trading activity.

| Horizon | Eligible dismissals | Distinct fixtures | Mean dismissed-team change | Mean opponent change | Mean draw change |
|---|---:|---:|---:|---:|---:|
| +1 | 385 | 349 | −5.13 | +7.23 | −0.16 |
| +5 | 262 | 243 | −8.63 | +10.43 | −1.41 |
| +10 | 178 | 173 | −9.18 | +10.77 | −1.17 |
| +15 | 127 | 125 | −8.89 | +9.98 | −1.12 |

Different horizons retain different events. Changes between these means must not be interpreted as pure evolution of the same sample. A common live cohort of 127 dismissals supports comparisons using the same events at every horizon.

Uncertainty uses **3,000 bootstrap resamples of whole fixtures**, seed 97. Resampling matches keeps their repeated observations together; means remain event-weighted. Intervals are percentile 95% intervals and are omitted below 10 fixtures. Contextual contrasts and secondary outcomes use nominal intervals without multiple-comparison adjustment.

## Overall response and match context

### Primary response

| Outcome at +5 | Mean change | 95% clustered CI |
|---|---:|---:|
| Dismissed team | −8.63 | [−9.85, −7.43] |
| Opponent | +10.43 | [9.23, 11.69] |
| Draw | −1.41 | [−2.54, −0.24] |

The dismissed-team median is **−7.75 pp**, with standard deviation **10.32 pp**. Its price decreases in **86.64%** of observations; the opponent's increases in **85.50%**. Both directions occur together in **79.4%** of observations. The response is systematic but not universal.

![Mean price responses across horizons for repository-valid and common-live cohorts](figures/red_card_poc/response_by_horizon.png)

*Figure 1. Two fixed cohorts across horizons. Shading shows pointwise 95% clustered intervals. The repository-valid cohort (273 events) uses repository freshness/isolation rules and does not impose the primary same-half restriction; the common live cohort (127) satisfies all four live horizons. These curves are not the changing-cohort means in the preceding table. Labels refer to grid offsets.*

### Score differential

| Pre-card goal differential | Events | Dismissed-team mean | Opponent mean | Draw mean |
|---|---:|---:|---:|---:|
| ≤−2 | 34 | −0.72 | +3.30 | −1.67 |
| −1 | 64 | −5.65 | +14.74 | −8.93 |
| 0 | 101 | −15.09 | +14.97 | +0.88 |
| +1 | 49 | −6.49 | +2.82 | +3.07 |
| ≥+2 | 14 | −2.33 | +1.95 | +1.42 |

Tied-game dismissals show the largest average decline: **−15.09 pp**, CI **[−16.91, −13.40]**, across 101 events in 94 fixtures. In 100 of those 101 events, the dismissed team's price decreases. Responses are smaller at large score margins, where win prices may already be close to zero or one. The ≥+2 group is small.

![Mean responses and confidence intervals by pre-card goal differential](figures/red_card_poc/response_by_score.png)

*Figure 2. +5 minute mean changes and nominal 95% fixture-bootstrap intervals. Event counts appear below each score category.*

For broader inference, the notebook compares Losing (98 events), Drawing (101) and Winning (63) using a joint fixture bootstrap.

| Dismissed-team contrast | Difference in mean change | 95% CI |
|---|---:|---:|
| Winning minus Drawing | +9.52 | [6.43, 13.00] |
| Losing minus Drawing | +11.14 | [9.05, 13.31] |
| Winning minus Losing | −1.62 | [−4.56, 1.39] |

Positive differences in the first two rows mean smaller declines than in tied matches. These are unadjusted associations, not isolated effects of score state.

![Individual dismissed-team changes by score state](figures/red_card_poc/score_state_distributions.png)

*Figure 3. Boxplots and individual observations show dispersion, positive changes and the −67.5 pp tied-game outlier. Section 8 investigates that observation rather than silently removing it.*

### Other contextual comparisons

| Factor | Category | Events | Mean dismissed-team change |
|---|---|---:|---:|
| Match phase | First half, grid minute ≤30 | 46 | −15.66 |
| Match phase | Rest of first half | 34 | −12.95 |
| Match phase | Second half, grid minute ≤60 | 44 | −10.63 |
| Match phase | Rest of second half | 138 | −4.58 |
| Starting win price | 0–25% | 156 | −5.62 |
| Starting win price | >25–50% | 41 | −21.22 |
| Starting win price | >50–75% | 28 | −13.96 |
| Starting win price | >75–100% | 37 | −3.31 |
| Dismissal | Direct red | 175 | −9.00 |
| Dismissal | Second yellow | 87 | −7.87 |

Earlier dismissals have larger average declines. The largest starting-price-band response is in the >25–50% group, where all 41 prices decline. Match phase, score state and starting price are related, and starting price is itself part of the change calculation. Bounds, mathematical coupling and regression to the mean complicate interpretation. Both dismissal types have negative mean responses; this analysis has not established a statistically significant difference between types.

## Robustness and data quality

### Alternative cohorts

| Cohort at +5 | Events | Mean change | 95% CI |
|---|---:|---:|---:|
| Primary horizon-specific live | 262 | −8.63 | [−9.85, −7.43] |
| Common live across horizons | 127 | −9.68 | [−11.32, −8.13] |
| Repository-valid | 273 | −6.63 | [−7.95, −5.22] |
| Buffered live | 220 | −9.01 | [−10.18, −7.84] |

The buffered cohort requires another two minutes of separation on each side from other major events. Direction remains consistent, although magnitude varies with selection. These cohorts answer slightly different questions and are not independent replications.

### Price sums and the influential fixture

Section 8 retains the original analysis and applies graded diagnostic restrictions: both the baseline and +5 sums must lie within the specified distance of one. These are not validated error thresholds, and no prices are normalized.

| Sample | Events / fixtures | Mean change | Median change | 95% CI for mean |
|---|---:|---:|---:|---:|
| Original primary | 262 / 243 | −8.63 | −7.75 | [−9.85, −7.43] |
| Both sums within 0.05 | 247 / 231 | −9.22 | −8.00 | [−10.46, −8.06] |
| Both sums within 0.10 | 251 / 234 | −9.05 | −8.00 | [−10.24, −7.88] |
| Both sums within 0.20 | 255 / 237 | −9.03 | −8.00 | [−10.26, −7.81] |
| Exclude Inter–Atalanta fixture | 261 / 242 | −8.40 | −7.50 | [−9.54, −7.23] |

Across all 477 dismissals, maximum sums are 1.665 at baseline and 1.945 at +5. Those two observations are outside the primary sample. Unusual sums can still occur inside it, but filtering them does not remove the average negative response.

The **−67.5 pp** observation is Inter–Atalanta on March 14, 2026. FotMob records an Atalanta equalizer at 82′, then an Inter second-yellow dismissal at 85′. Inter's baseline win quote is still **0.855**, drops to **0.305** in the following grid row, and reaches **0.180** at +5. This is consistent with earlier goal repricing entering the measured change through delayed updates or uncertain timing. It does not establish the exact cause or separate the two event responses.

The earlier goal lies three grid minutes before the dismissal, outside the primary two-minute exclusion but inside the buffered exclusion. Endpoint sums of **0.9925** and **0.9950** pass every sum restriction, showing why sum checks alone are insufficient. Excluding the entire fixture removes one event and shifts the mean by only **+0.23 pp**. This is a post-hoc influence check, not a revision of the primary result.

## Comparison with ordinary gameplay

### Control design

Section 9 selects at most one control per primary dismissal, within the **same match, focal team and half**. It matches exactly on focal-team score differential and both teams' existing red-card counts, with starting win prices within **10 pp** and match times within **15 minutes**. Control score/red state is measured at the baseline row's start. The focal team is fixed as the team receiving the paired dismissal, never chosen based on which control price falls.

Candidate controls use the same −2/+5 endpoints, three-minute freshness rule and same-half requirements. Realistic controls have no recorded major events in rows −2 through +5, but may contain yellows or substitutions. All primary event windows are reserved; controls cannot overlap them or one another. Centers must be at least eight grid minutes apart. Among candidates, minimize time gap/15 plus starting-price gap/0.10, break ties by earlier time, and process events in fixture/time/order sequence. Subsequent changes never determine selection.

The strict sensitivity retains already selected pairs with **no recorded event of any available type** in their control rows. It consults the full event table, including VAR categories absent from minute counts, and excludes fixtures containing untimed events. Strict controls still may contain unrecorded shots, corners or other incidents.

| Event sample | Events | Fixtures | Mean red-card change | Drawing share | Mean match minute |
|---|---:|---:|---:|---:|---:|
| All primary reds | 262 | 243 | −8.63 | 38.55% | 58.21 |
| Matched reds | 159 | 152 | −8.14 | 42.77% | 59.87 |
| Unmatched reds | 103 | 100 | −9.38 | 32.04% | 55.65 |
| Strict subset reds | 56 | 56 | −12.98 | 48.21% | 42.18 |

Matching retains **60.7%** of primary dismissals. The median time gap is **8 minutes** (maximum 15); the median starting-price gap is **1.50 pp** (maximum 10). All selected controls precede the dismissal. Matching existing reds generally favors earlier windows, so residual match-time differences remain. Fixture counts across matched and unmatched groups can overlap.

### Matched results

Bootstrap resampling carries red-card/control pairs together within each sampled fixture. The primary statistic is the event-weighted mean paired difference. Median contrasts below are differences between sample medians, not medians of individual pair differences. Proportion differences are percentage points.

| Metric | Red cards | Realistic controls | Red minus control | 95% CI for difference |
|---|---:|---:|---:|---:|
| Mean signed change (pp) | −8.14 | −0.16 | −7.98 | [−9.35, −6.62] |
| Median signed change (pp) | −7.00 | −0.45 | −6.55 | [−9.40, −3.85] |
| Mean absolute change (pp) | 9.61 | 1.99 | 7.62 | [6.37, 8.84] |
| Median absolute change (pp) | 8.00 | 1.00 | 7.00 | [4.92, 9.00] |
| Focal-team price down (%) | 86.79 | 54.72 | 32.08 | [24.22, 39.87] |
| Team down and opponent up (%) | 79.25 | 26.42 | 52.83 | [44.38, 61.15] |

Red-card windows show larger negative changes and larger absolute movements. However, the expected directional pattern also occurs in **26.42% of controls**; direction alone cannot identify a dismissal.

![Cumulative distributions of signed and absolute changes for matched reds and controls](figures/red_card_poc/red_vs_control_distributions.png)

*Figure 4. Each curve gives the fraction of windows at or below a given change. These are the 159 matched pairs, not the full 262-event sample. Ordinary control movements concentrate near zero; red-card movements are broader and more negative. The curves still overlap.*

| Strict subset metric | Red cards | Controls | Difference | 95% CI for difference |
|---|---:|---:|---:|---:|
| Mean signed change (pp) | −12.98 | −0.35 | −12.63 | [−15.05, −10.21] |
| Median signed change (pp) | −13.00 | −0.50 | −12.50 | [−15.75, −8.25] |
| Mean absolute change (pp) | 13.78 | 1.51 | 12.27 | [9.95, 14.56] |
| Median absolute change (pp) | 13.00 | 1.00 | 12.00 | [8.75, 16.50] |
| Focal-team price down (%) | 96.43 | 57.14 | 39.29 | [26.79, 51.79] |
| Team down and opponent up (%) | 92.86 | 30.36 | 62.50 | [48.21, 75.00] |

The strict subset supports the same direction, but contains earlier dismissals and more tied matches. Its larger contrast cannot be attributed solely to stricter control filtering: the red-card sample also changes.

A descriptive histogram overlap measure sums the smaller probability mass in each common 5-pp bin from −100 to +100. Overlap is **45.91%** for realistic pairs and **21.43%** for the strict subset. These values depend on bin width and placement; they are neither classification accuracy nor detection error rates. No price-sum filtering or outlier removal is applied in Section 9.

## Lessons and limitations

- **Timing and earlier events matter.** A nominally isolated dismissal can still include delayed repricing after an earlier goal. Approximate event times do not support second-level reaction claims.
- **Fresh quotes are not necessarily informative trades.** Quote age does not reveal liquidity, trade size or synchronization across the three markets. Price-sum restrictions are diagnostics, not proof of data errors.
- **Eligibility changes the population.** Same-half rules remove many late dismissals; longer horizons retain fewer events. Matching excludes 103 primary observations, and all controls precede their paired dismissal.
- **Contextual comparisons are unadjusted.** Time, score and starting prices are related. Bounded prices and starting-price coupling can produce apparent patterns without identifying independent effects.
- **Uncertainty has limits.** Fixture clustering addresses within-match repetition, not timing error, omitted incidents or dependence across matches during shared market disruptions. Secondary intervals are not multiplicity-adjusted.
- **Difference does not imply detection.** Known-event orientation uses information unavailable to an anonymous market-only detector. Distribution overlap and ordinary directional changes prevent translating mean differences into detection performance.

The existing goal notebook uses first-half opening goals, strict pre/post event-interval observations and a five-minute freshness allowance. Its estimates should not be directly compared with these red-card estimates until measurement rules are harmonized.

## POC conclusion and spring work

The fall experiment demonstrates that major-event responses can be studied reproducibly with the group's aligned data. Red-card windows show a consistent average directional response, meaningful variation across match contexts, and larger changes than contextually comparable no-major-event windows. Limited sensitivity checks preserve those conclusions.

A suitable semester-report statement is:

> Known red cards are associated with substantial, context-dependent market-price changes that differ from comparable no-major-event windows. These findings motivate investigating whether events can be reconstructed from price trajectories, while overlapping distributions and timing uncertainty leave reliable event detection unproven.

Spring work can assess explanatory regression, harmonized goals-versus-red-card comparisons, and event detection with evaluation on held-out matches. Additional events and broader dynamics such as attacking momentum require evidence and suitable event data before expanding the claims. No predictive modeling is needed to complete this POC.

## Reproducibility and notebook map

| Notebook sections | Work completed |
|---|---|
| 1–3 | Load inputs, validate dismissals, orient outcomes, construct eligible cohorts |
| 4–6 | Overall responses, score-state comparisons and contextual summaries |
| 7 | Alternative cohorts and joint market directions |
| 8 | Price-sum restrictions and influential-fixture investigation |
| 9 | Matched realistic controls, strict subset, clustered contrasts and distributions |

Run [the notebook](../notebooks/red_card_event_study.ipynb) from the repository root or `notebooks/`, using the existing Python environment with pandas, NumPy, Matplotlib and Jupyter. It reads local data and makes no API requests. Running it in place updates saved outputs:

```bash
python -m jupyter nbconvert --to notebook --execute --inplace notebooks/red_card_event_study.ipynb
```

Required files in `data/processed/` are `event_view.csv`, `match_clock.csv`, `match_events.csv` and Alex's `match_minutes.csv.gz`. Raw `match_prices.csv.gz` is not required. The compressed minute dataset is Git-ignored and must be supplied separately to collaborators. The notebook prints input hashes; the verified principal inputs are:

```text
event_view.csv
06446cf06a1832453775eff420863e0f144f77f3d0cbc1a32ef0d26b12946c4f

match_minutes.csv.gz
1517592d789582e351b1cdbd31e286b5d5d610bf58c3935a6e53a1f50bca906e
```

Report tables summarize executed notebook outputs, rounded to two decimals. The four PNGs in `reports/figures/red_card_poc/` are extracted directly from saved notebook figures. When the analysis changes, refresh both the report numbers and those images. Sections 1–7 were preserved when Sections 8–9 were appended; the primary estimate was not replaced by a sensitivity result.
