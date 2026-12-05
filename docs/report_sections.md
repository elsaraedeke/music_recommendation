# Physical Design and Evaluation

These sections use the December 4, 2026 results in [physical_design.json](../evaluation/results/physical_design.json) and [recommendation_quality.json](../evaluation/results/recommendation_quality.json).

## 5 Physical Design

We focused on dashboard totals, listening history, genre recommendations, and audio similarity. The baseline includes primary key and uniqueness indexes, including the partial index that prevents duplicate Last.fm imports. We compared two additional B-tree indexes on listening history:

- `(user_id, played_when DESC, history_id DESC)` supports filtering by listener and date. The final history ID breaks ties between events with the same timestamp.
- `(user_id, track_id, played_when)` supports checking whether a listener heard a particular song before a cutoff.

We selected the first index for its dashboard and history improvements at 712 KiB of storage. The alternative used 1,040 KiB and had slightly lower medians for all four queries in this run. Both together used 1,752 KiB without improving on the best single index. We kept the smaller index because the additional measured gains were small and the extra storage was not justified for this workload.

The selected index is in `database/indexes.sql`. It remains separate from `schema.sql` so fresh experiments retain their baseline. The benchmark checks that results match across configurations, then rolls back its candidate indexes. Applying the selected index to the application database is a separate step.

## 7 Evaluation

### 7.1 Query performance

We tested a local PostgreSQL 18.6 database with Python 3.12.10 on macOS arm64. It contained 28,352 songs, 100 synthetic listeners, and 17,509 listening events. We used the most active listener, user 341173. Dashboard and history queries covered May through October 2026. Recommendations used a September 1 cutoff and requested ten songs.

Each query ran three warmups and 15 timed executions per configuration. The table reports median time for executing SQL and fetching results with a warm local cache. It excludes Streamlit caching and remote database latency.

| Configuration | Dashboard ms | History ms | Genre ms | Audio ms | Added KiB |
|---|---:|---:|---:|---:|---:|
| Baseline | 3.828 | 5.374 | 43.771 | 75.544 | 0 |
| User/date | 3.088 | 4.619 | 42.356 | 74.664 | 712 |
| User/track/date | 3.055 | 4.605 | 42.128 | 73.626 | 1,040 |
| Both | 3.220 | 4.871 | 42.390 | 74.475 | 1,752 |

The user/date index reduced dashboard time by 19.3% and history time by 14.1%. The baseline history plan scanned all 17,509 events and filtered out 17,212. With the index, a bitmap index scan and bitmap heap scan retrieved the same 297 matches. Both plans still sorted after the joins.

Genre and audio medians decreased by 3.2% and 1.2% with this index. These results come from one listener, one date range, and a fixed configuration order. They do not establish statistical significance or measure concurrent use and write costs. Full plans, timing samples, quartiles, and SQL fingerprints are saved in the JSON results.

### 7.2 Recommendation quality

We compared popularity, the original duration-weighted genre method, the current completion-weighted genre method, and audio similarity (`audio_v1`). The current genre method splits each listen across its genre labels and fills gaps with popular unheard songs.

Audio similarity first identifies the listener's favorite genre from completion-weighted history. Within that genre, it builds a profile using nine audio features, with loudness and tempo scaled to the same 0 to 1 range as the other features. Each listen is weighted by completion and divided across its genre labels. The query selects the three features with the lowest weighted variance and scores unheard songs in the favorite genre as `3 - average absolute difference` from their profile means. Smaller differences rank higher. Songs without a usable audio match fall back to genre preferences or popularity.

Validation used July through August, and testing used September through October. Each method requested ten unheard songs using history before its window. Relevant targets were unheard songs later played to at least 80% completion within that window.

Precision@10 is hits divided by ten. Recall divides hits by distinct relevant targets. NDCG discounts hits at lower ranks and normalizes against the ideal ranking. We averaged these metrics across users with relevant targets, 92 in validation and 93 in testing. Catalog coverage and list completeness included all 100 users.

| Method | Validation precision@10 | Test precision@10 | Test recall@10 | Test NDCG@10 | Distinct test songs | Mean test ms |
|---|---:|---:|---:|---:|---:|---:|
| Popularity | 0.2174% | 0.2151% | 0.0765% | 0.2203% | 11 | 11.90 |
| Original genre | 0.6522% | 0.2151% | 0.0645% | 0.2203% | 76 | 38.45 |
| Current genre | 0.7609% | 0.2151% | 0.0645% | 0.2203% | 76 | 44.29 |
| Audio similarity | 0.8696% | 0.2151% | 0.0556% | 0.2512% | 803 | 71.27 |

All methods returned ten songs per user. Audio similarity had the highest validation precision, with eight hits compared with the current genre method's seven. In testing, all four methods had two hits and the same precision. Audio had slightly higher NDCG but lower recall. It covered 803 songs, or 2.8323% of the catalog, compared with popularity's 11 songs, or 0.0388%. These results show broader coverage at higher query cost, without establishing better test accuracy. Coverage alone does not demonstrate user satisfaction or diversity within each list.

The quality experiment ran read-only without the optional index. Its timings are means across users, unlike the repeated medians for one listener in Section 7.1. Synthetic behavior, few hits, and inspection of the test period during development limit conclusions. Audio features use fixed scales, and the favorite-genre restriction may overlook interests outside that genre. No cold-start user had validation targets, and only one had test targets. We need new listening data before claiming generalization or reliable cold-start quality.

### 7.3 Database correctness

All 92 automated tests passed, including database tests in an empty local database. They cover analytics, cutoff handling, audio distances and fallbacks, deterministic ranking, Last.fm deduplication, invalid references, and rollback. The audio upgrade tests check key and mode validation, preserve existing feature values and earlier saved lists, and reject missing source metadata without partial changes. Duration triggers reject oversized listens and song edits that would invalidate existing events. Transaction tests verify that failed imports and recommendation saves leave no partial records. Concurrent stress testing remains future work.

Setup, test, and evaluation commands are in the [README](../README.md).
