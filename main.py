"""
Streaming Service Catalog Cleaner
==================================
Reads a corrupted CSV of TV episodes, normalizes fields, discards
unrecoverable records, deduplicates with Union-Find, and writes:
  - episodes_clean.csv  : normalized, deduplicated catalog
  - report.md           : data quality report

Usage:
    python main.py [input.csv]          # defaults to 'dataset.csv'
"""

import sys
import pandas as pd
from dataclasses import dataclass
from collections import defaultdict


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

@dataclass
class Stats:
    """
    Single source of truth for every metric that appears in the quality report.

    Fields are mutually exclusive by design — see validate_and_discard for
    how the two discard rules are kept independent so total_discarded is exact.
    total_corrected counts rows (not individual field occurrences), so it
    cannot be reconstructed by summing the per-field corrected_* counters.
    """
    total_input:         int = 0
    discarded_no_series: int = 0   # Series Name empty → episode unidentifiable
    discarded_no_info:   int = 0   # Ep + Title + Date all missing → nothing to match on
    corrected_season:    int = 0   # Season forced to 0 from an invalid value
    corrected_episode:   int = 0   # Episode forced to 0 from an invalid value
    corrected_title:     int = 0   # Title set to "Untitled Episode"
    corrected_date:      int = 0   # Date set to "Unknown" from a present-but-wrong value
    total_corrected:     int = 0   # Rows with ≥ 1 corrected field (not a sum of above)
    duplicates_detected: int = 0
    total_output:        int = 0

    @property
    def total_discarded(self) -> int:
        # Safe to add because the two counters are guaranteed mutually exclusive:
        # discarded_no_info is only evaluated on rows that survived Rule 1.
        return self.discarded_no_series + self.discarded_no_info


# ---------------------------------------------------------------------------
# 1. Load
# ---------------------------------------------------------------------------

_EXPECTED_COLUMNS = [
    "Series Name", "Season Number", "Episode Number", "Episode Title", "Air Date"
]


def load_csv(path: str) -> pd.DataFrame:
    """
    Reads every value as str to stop pandas from silently coercing numbers or
    dates before our own validation logic runs. BOM-safe for Windows exports.
    Missing columns are created empty rather than crashing.
    """
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    df.columns = [c.strip() for c in df.columns]
    for col in _EXPECTED_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    return df[_EXPECTED_COLUMNS].copy()


# ---------------------------------------------------------------------------
# 2. Normalize
# ---------------------------------------------------------------------------

def _parse_int_field(raw: str) -> tuple:
    """
    Maps a raw field to (integer_value, was_corrected).

    Empty string  → (0, False): absence is missing data, not a correction.
    Anything else that is not a clean positive integer → (0, True): a real
    correction happened (e.g. "one", "-5", "3.5" → 0).
    """
    val = raw.strip()
    if not val:
        return 0, False
    try:
        n = int(val)
        # "01" → 1: the representation changed, counts as corrected.
        return (n, str(n) != val) if n > 0 else (0, val != "0")
    except ValueError:
        return 0, True


def normalize_fields(df: pd.DataFrame, stats: Stats) -> pd.DataFrame:
    """
    Cleans every field and records correction counts in stats.

    Also creates auxiliary lowercase columns (SeriesName_norm, EpisodeTitle_norm)
    used by deduplicate() for key comparison — built here once to avoid
    repeating .str.lower() in the deduplication pass.
    """
    df = df.copy() # copy to avoid modifying the original dataframe

    # Series Name: trim + collapse internal spaces + Title Case
    df["Series Name"] = (
        df["Series Name"]
        .apply(lambda s: " ".join(s.split()))
        .apply(lambda s: s.title() if s else s)
    )
    df["SeriesName_norm"] = df["Series Name"].str.lower()

    # Season / Episode: .str[0] and .str[1] index into the returned tuple
    # without traversing the Series twice.
    season_parsed            = df["Season Number"].apply(_parse_int_field)
    df["Season Number"]      = season_parsed.str[0]
    season_corrected         = season_parsed.str[1]
    stats.corrected_season  += int(season_corrected.sum())

    episode_parsed           = df["Episode Number"].apply(_parse_int_field)
    df["Episode Number"]     = episode_parsed.str[0]
    episode_corrected        = episode_parsed.str[1]
    stats.corrected_episode += int(episode_corrected.sum())

    # Episode Title
    df["Episode Title"]    = df["Episode Title"].apply(lambda s: " ".join(s.split())).apply(lambda s: s.title() if s else s)
    title_missing          = df["Episode Title"] == ""
    df.loc[title_missing, "Episode Title"] = "Untitled Episode"
    stats.corrected_title += int(title_missing.sum())
    df["EpisodeTitle_norm"] = df["Episode Title"].str.lower()

    # Air Date: only present-but-wrong values count as corrected_date;
    # a field that was already empty is missing data, not a correction.
    raw_date     = df["Air Date"].str.strip()
    was_present  = raw_date != ""
    parsed_dates = pd.to_datetime(raw_date, errors="coerce", format="mixed")
    date_invalid = was_present & parsed_dates.isna()
    stats.corrected_date += int(date_invalid.sum())
    df["Air Date"] = parsed_dates.apply(
        lambda d: d.strftime("%Y-%m-%d") if pd.notna(d) else "Unknown"
    )

    # total_corrected: rows (not field occurrences) → use | not +
    stats.total_corrected += int(
        (season_corrected | episode_corrected | title_missing | date_invalid).sum()
    )

    return df


# ---------------------------------------------------------------------------
# 3. Discard
# ---------------------------------------------------------------------------

def validate_and_discard(df: pd.DataFrame, stats: Stats) -> pd.DataFrame:
    """
    Applies both discard rules in sequence so they are mutually exclusive,
    which makes total_discarded = discarded_no_series + discarded_no_info exact.

    Rule 1 — empty Series Name: an episode cannot be identified without it.
    Rule 2 — applied only to Rule 1 survivors: Episode Number == 0 AND
             Title == "Untitled Episode" AND Air Date == "Unknown"
             leaves nothing to match or display, so the record is useless.
    """
    no_series = df["Series Name"] == ""
    stats.discarded_no_series += int(no_series.sum())
    df = df[~no_series].reset_index(drop=True)

    no_info = (
        (df["Episode Number"] == 0) &
        (df["Episode Title"]  == "Untitled Episode") &
        (df["Air Date"]       == "Unknown")
    )
    stats.discarded_no_info += int(no_info.sum())
    return df[~no_info].reset_index(drop=True)


# ---------------------------------------------------------------------------
# 4. Deduplicate — Union-Find (Disjoint Set Union)
# ---------------------------------------------------------------------------

class UnionFind:
    """
    Groups duplicate records by merging their equivalence sets.

    Path compression (find) + union by rank give O(α(n)) amortised per
    operation — effectively O(1) at any realistic dataset size.

    Chosen over a graph + BFS approach because it uses O(n) memory
    (two flat arrays) and cleanly separates two concerns:
      - grouping  (union / find): which records are the same episode?
      - selection (_quality_score): which duplicate is the best record?
    """

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))
        self.rank   = [0] * n

    def find(self, x: int) -> int:
        """Return the root of x's set, flattening the path as a side-effect."""
        if self.parent[x] != x:
            self.parent[x] = self.find(self.parent[x])
        return self.parent[x]

    def union(self, x: int, y: int) -> None:
        """Merge the sets of x and y; no-op if already in the same set."""
        rx, ry = self.find(x), self.find(y)
        if rx == ry:
            return
        if self.rank[rx] < self.rank[ry]:
            rx, ry = ry, rx
        self.parent[ry] = rx
        if self.rank[rx] == self.rank[ry]:
            self.rank[rx] += 1

    def components(self, indices) -> dict:
        """Return {root: [member indices]} for every index in the collection."""
        groups = defaultdict(list)
        for i in indices:
            groups[self.find(i)].append(i)
        return groups


def _duplicate_keys(row: pd.Series) -> list:
    """
    Returns every composite key under which this row can be a duplicate.

    KEY_A — always: (series, season, episode)
        Normal case where both numbers are present.

    KEY_B — season unknown (0): (series, 0, episode, title)
        When the season was lost, episode + title still identify the episode.
        Guard: episode != 0 and title is not the placeholder, to avoid
        merging two unrelated "unknown" episodes on the same show.

    KEY_C — episode unknown (0): (series, season, 0, title)
        Mirror of KEY_B with season and episode roles swapped.

    Emitting multiple keys per row is what enables transitive merging:
    A shares KEY_A with B, B shares KEY_C with C → all three end up in one
    group even though A and C share no key directly.
    """
    sn   = row["SeriesName_norm"]
    sea  = int(row["Season Number"])
    ep   = int(row["Episode Number"])
    titl = row["EpisodeTitle_norm"]

    keys = [("A", sn, sea, ep)]

    if sea == 0 and ep != 0 and titl != "untitled episode":
        keys.append(("B", sn, 0, ep, titl))

    if ep == 0 and sea != 0 and titl != "untitled episode":
        keys.append(("C", sn, sea, 0, titl))

    return keys


def _quality_score(row: pd.Series) -> int:
    """
    Scores how complete a record is. Higher = preferred representative.
    Weights are spaced so a single valid Air Date outweighs any combination
    of lower-tier fields — matching the PDF's stated priority order exactly.
    """
    score  = 100 if row["Air Date"]      != "Unknown"          else 0
    score += 50  if row["Episode Title"] != "Untitled Episode" else 0
    score += 10  if int(row["Season Number"])  > 0             else 0
    score += 10  if int(row["Episode Number"]) > 0             else 0
    return score


def deduplicate(df: pd.DataFrame, stats: Stats) -> pd.DataFrame:
    """
    Two-pass deduplication.

    Pass 1 — build equivalence classes:
        For each row, compute its duplicate keys. If a key was seen before,
        call union(this_row, prior_row). Transitivity propagates automatically.

    Pass 2 — pick the best record per component:
        Score each row; ties go to the earliest row in the original file.
    """
    if df.empty:
        return df

    uf      = UnionFind(len(df))    
    key_map: dict = {}

    for i, row in df.iterrows():
        for key in _duplicate_keys(row):
            if key in key_map:
                uf.union(i, key_map[key])
            else:
                key_map[key] = i

    best_indices = []
    for _, members in uf.components(df.index).items():
        best = min(members, key=lambda i: (-_quality_score(df.loc[i]), i))
        best_indices.append(best)

    stats.duplicates_detected += len(df) - len(best_indices)
    return df.loc[sorted(best_indices)].reset_index(drop=True)


# ---------------------------------------------------------------------------
# 5. Output
# ---------------------------------------------------------------------------

_OUTPUT_COLUMNS = {
    "Series Name":    "SeriesName",
    "Season Number":  "SeasonNumber",
    "Episode Number": "EpisodeNumber",
    "Episode Title":  "EpisodeTitle",
    "Air Date":       "AirDate",
}


def save_clean_catalog(df: pd.DataFrame, path: str) -> None:
    """
    Selects only the 5 spec columns (dropping auxiliary norm columns),
    renames them to the required output format, and sorts the catalog
    alphabetically by series then numerically by season/episode.
    """
    df_out = df.rename(columns=_OUTPUT_COLUMNS)[list(_OUTPUT_COLUMNS.values())].copy()
    df_out.sort_values(["SeriesName", "SeasonNumber", "EpisodeNumber"], inplace=True)
    df_out.to_csv(path, index=False, encoding="utf-8")


def write_quality_report(stats: Stats, path: str) -> None:
    """Writes report.md as required by the spec."""
    report = f"""\
# Streaming Service – Catalog Quality Report

## Summary

| Metric                   | Count |
|--------------------------|------:|
| Input records            | {stats.total_input} |
| Output records           | {stats.total_output} |
| Discarded entries        | {stats.total_discarded} |
| Corrected entries        | {stats.total_corrected} |
| Duplicates removed       | {stats.duplicates_detected} |

## Discarded Entries ({stats.total_discarded} total)

| Reason                                                       | Count |
|--------------------------------------------------------------|------:|
| Missing Series Name                                          | {stats.discarded_no_series} |
| Episode Number + Title + Air Date all missing simultaneously | {stats.discarded_no_info} |

## Corrections & Normalization ({stats.total_corrected} rows affected)

| Field          | Applied Default       | Rows corrected |
|----------------|-----------------------|---------------:|
| Season Number  | `0`                   | {stats.corrected_season} |
| Episode Number | `0`                   | {stats.corrected_episode} |
| Episode Title  | `"Untitled Episode"`  | {stats.corrected_title} |
| Air Date       | `"Unknown"`           | {stats.corrected_date} |

> `Corrected entries` counts rows with at least one corrected field — not the
> sum of the column above (a single row can have multiple corrections).
>
> `Air Date` corrections count only fields that were present but invalid
> (e.g. "Not Aired", "2022-40-99"). Fields that were simply empty are not
> counted as corrections.

## Deduplication Strategy

### Duplicate-Identity Keys

Two records are duplicates when they share **any** of the following keys.
All values are normalized before comparison: trimmed, collapsed spaces, lowercased.

| Key   | Fires when                                           | Composite key |
|-------|------------------------------------------------------|---------------|
| KEY_A | Always                                               | `(series, season, episode)` |
| KEY_B | `season == 0` and `episode != 0` and title is known | `(series, 0, episode, title)` |
| KEY_C | `episode == 0` and `season != 0` and title is known | `(series, season, 0, title)` |

`"Untitled Episode"` is intentionally excluded from KEY_B and KEY_C — it is a
placeholder, not a real title, and must not trigger false matches between two
unrelated unknown episodes on the same show.

---

### Algorithm Comparison

| Approach                   | Handles transitivity | Time         | Memory    | Quality selection | Decision        |
|----------------------------|:--------------------:|--------------|-----------|:-----------------:|-----------------|
| Pandas `duplicated()` masks | No                  | O(n·k)       | O(n)      | No                | Rejected        |
| Single dict (greedy)       | No                   | O(n)         | O(n)      | Partial           | Rejected        |
| Graph + BFS/DFS            | Yes                  | O(n + e)     | O(n + e)  | Yes               | Rejected        |
| **Union-Find (chosen)**    | **Yes**              | **O(n·a(n))**| **O(n)**  | **Yes**           | **Chosen**      |

**Pandas `duplicated()` masks** fails for two independent reasons: (1) each mask
is computed on the full unchanged DataFrame, so a chain A-B via KEY_A and B-C
via KEY_C is never resolved — B gets removed by mask_a before mask_c can link it
to C; (2) `keep="first"` blindly retains the first occurrence with no mechanism
to prefer a more complete record.

**Single dict (greedy)** registers each key the first time and merges on
collision, but once record B is absorbed into A's group its other keys are never
re-evaluated. It also cannot merge two already-existing groups when a new record
links them.

**Graph + BFS/DFS** correctly handles transitivity by building an adjacency list
and finding connected components, but requires O(n + e) memory where e can reach
O(n²) for heavily duplicated data, and carries BFS/DFS traversal overhead.

---

### Chosen Algorithm: Union-Find (Disjoint Set Union)

Union-Find represents each record as a node in a forest. Every node starts as
its own root. `union(i, j)` merges the trees of i and j; `find(i)` returns the
root of i's tree, identifying its group.

**Two optimizations keep every operation at O(a(n)) amortised — effectively O(1):**

- **Path compression** (inside `find`): while walking up to the root, every
  visited node is rewired to point directly to the root. The tree becomes almost
  flat after the first traversal, so future calls on the same node cost O(1).

- **Union by rank** (inside `union`): always attach the shorter tree under the
  taller one. This bounds tree height at O(log n), preventing the degenerate
  linked-list shape that would make `find` slow.

**Two-pass algorithm:**

Pass 1 — build equivalence classes:
  For each row i, compute its duplicate keys.
  For each key: if already in key_map → `union(i, key_map[key])`.
               else → `key_map[key] = i` (register first occurrence).
  Transitivity propagates automatically: if A unions with B and B unions with C,
  all three share the same root without any explicit A-C comparison.

Pass 2 — select the best record per group:
  `uf.components()` returns {{root: [member indices]}}.
  For each group, pick the member with the highest quality score.
  Ties go to the member with the smallest index (first in the original file).

This two-pass structure cleanly separates the two concerns of the problem:
grouping (who is a duplicate of whom) and selection (which duplicate to keep).

---

### Record Selection within a Duplicate Group

| Condition                                      | Points |
|------------------------------------------------|-------:|
| Valid Air Date (not `"Unknown"`)               | +100 |
| Known Episode Title (not `"Untitled Episode"`) | +50 |
| Valid Season Number (> 0)                      | +10 |
| Valid Episode Number (> 0)                     | +10 |

Weights are spaced so no combination of lower-tier fields can outweigh a single
higher-tier one (e.g. a valid Air Date always beats any title/season/episode).
Ties are broken by **first occurrence** in the original file.

```python
best = min(members, key=lambda i: (-_quality_score(df.loc[i]), i))
```

The negated score turns "find maximum" into a `min()` call.
The second element `i` breaks ties by index — the smaller (earlier) index wins.
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(report)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def run_pipeline(input_path: str) -> None:
    """
    Orchestrates all five stages in sequence.
    Kept as a named function (not inlined in __main__) so the full pipeline
    can be imported and tested without running as a script.
    """
    stats = Stats()

    df = load_csv(input_path)
    stats.total_input = len(df)
    print(f"[load]        {stats.total_input} records read from '{input_path}'")

    df = normalize_fields(df, stats)
    print(
        f"[normalize]   corrections — "
        f"season: {stats.corrected_season}, "
        f"episode: {stats.corrected_episode}, "
        f"title: {stats.corrected_title}, "
        f"date: {stats.corrected_date}  "
        f"(rows with >= 1 correction: {stats.total_corrected})"
    )

    df = validate_and_discard(df, stats)
    print(
        f"[discard]     {stats.total_discarded} records dropped "
        f"(no series: {stats.discarded_no_series}, "
        f"no identifying info: {stats.discarded_no_info})"
    )

    df = deduplicate(df, stats)
    stats.total_output = len(df)
    print(
        f"[deduplicate] {stats.total_output} unique episodes kept, "
        f"{stats.duplicates_detected} duplicate(s) removed"
    )

    save_clean_catalog(df, "episodes_clean.csv")
    print("[write]       episodes_clean.csv saved")

    write_quality_report(stats, "report.md")
    print("[write]       report.md saved")


if __name__ == "__main__":
    input_path = sys.argv[1] if len(sys.argv) > 1 else "dataset.csv"
    run_pipeline(input_path)
