# Streaming Service – Catalog Quality Report

## Summary

| Metric                   | Count |
|--------------------------|------:|
| Input records            | 26 |
| Output records           | 19 |
| Discarded entries        | 2 |
| Corrected entries        | 12 |
| Duplicates removed       | 5 |

## Discarded Entries (2 total)

| Reason                                                       | Count |
|--------------------------------------------------------------|------:|
| Missing Series Name                                          | 1 |
| Episode Number + Title + Air Date all missing simultaneously | 1 |

## Corrections & Normalization (12 rows affected)

| Field          | Applied Default       | Rows corrected |
|----------------|-----------------------|---------------:|
| Season Number  | `0`                   | 4 |
| Episode Number | `0`                   | 3 |
| Episode Title  | `"Untitled Episode"`  | 3 |
| Air Date       | `"Unknown"`           | 3 |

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
  `uf.components()` returns {root: [member indices]}.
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
