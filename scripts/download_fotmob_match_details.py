"""Step 1b: download FotMob match details for every linked fixture.

What it does
    Reads data/processed/fixture_links.csv (built by build_fixture_links.py)
    and downloads FotMob's full match details for every game that is linked
    and finished. Each game is saved whole, with nothing filtered out, to
    data/raw/fotmob_match_details/<fotmob_match_id>.json. That file holds the
    event list (goals, cards, subs, VAR, missed penalties) and the real start
    and end time of each half, which later steps use to put events in UTC.

How it relates to the existing pipeline
    The download itself is fetch_match_details from
    soccer_goal_response_pilot.py, unchanged. Files go to the same folder in
    the same format, so this script and build_soccer_goal_event_study_data.py
    share one cache: whatever either one has downloaded, the other reuses.
    The difference is which games get downloaded. The opening-goal builder
    only fetches games its own matcher links (about 1,260); this script
    fetches every game in fixture_links.csv (about 2,296), and does nothing
    else (no prices, no goal tables).

Running it
    Games already on disk are skipped, and a failed download is recorded and
    skipped rather than stopping the run, so an interrupted or partly failed
    run is finished by starting it again. It pauses briefly after each real
    download to keep the request rate low.

Output
    data/processed/fotmob_match_details_manifest.csv, one row per game:
    fixture_id, fotmob_match_id, status (cached / downloaded / error),
    raw_ref (where the file is), details_finished, error.

    python scripts/download_fotmob_match_details.py --limit 20   # small test
    python scripts/download_fotmob_match_details.py              # everything
"""
from __future__ import annotations

import argparse
import time

import pandas as pd

if __package__:
    from . import soccer_goal_response_pilot as pilot
else:
    import soccer_goal_response_pilot as pilot

LINKS_PATH = pilot.ROOT / "data" / "processed" / "fixture_links.csv"
MANIFEST_PATH = pilot.ROOT / "data" / "processed" / "fotmob_match_details_manifest.csv"
DETAILS_DIR = pilot.RAW / "fotmob_match_details"
DELAY_SECONDS = 0.3   # pause after each real download, to be polite to FotMob


def fetch_one(match_id: str) -> dict:
    """Make sure one match's details are on disk; report what happened."""
    already_cached = (DETAILS_DIR / f"{match_id}.json").exists()
    try:
        details, raw_ref = pilot.fetch_match_details(match_id, refresh=False)
    except Exception as error:
        return {"status": "error", "raw_ref": None, "details_finished": None,
                "error": f"{type(error).__name__}: {error}"}
    if not already_cached:
        time.sleep(DELAY_SECONDS)
    status = (details.get("header") or {}).get("status") or {}
    return {"status": "cached" if already_cached else "downloaded", "raw_ref": raw_ref,
            "details_finished": status.get("finished"), "error": None}



def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None, help="only the first N games (for testing)")
    args = parser.parse_args()

    links = pd.read_csv(LINKS_PATH, dtype={"fixture_id": str, "fotmob_match_id": str})
    todo = links[links["fotmob_match_id"].notna() & links["fotmob_finished"].eq(True)]
    if args.limit:
        todo = todo.head(args.limit)
    print(f"{len(todo):,} linked, finished games to check")

    rows = []
    for number, link in enumerate(todo.to_dict("records"), start=1):
        result = fetch_one(link["fotmob_match_id"])
        rows.append({"fixture_id": link["fixture_id"], "fotmob_match_id": link["fotmob_match_id"], **result})
        if number % 100 == 0 or number == len(todo):
            print(f"  {number:,}/{len(todo):,}")

    manifest = pd.DataFrame(rows)
    manifest.to_csv(MANIFEST_PATH, index=False)
    print("\n" + manifest["status"].value_counts().to_string())
    errors = manifest[manifest["status"].eq("error")]
    if not errors.empty:
        print(f"\n{len(errors)} errors (rerun the script to retry them):")
        print(errors[["fixture_id", "fotmob_match_id", "error"]].head(10).to_string(index=False))
    print(f"\nwrote {MANIFEST_PATH}")


if __name__ == "__main__":
    main()