# Recommendation quality

We compare popularity, the original duration-weighted genre query, and the current genre query. The current query counts each full listen equally, weights partial listens by completion, and splits each listen across its genre labels. It averages genre weights for each candidate and fills remaining spots with popular unheard songs. This comparison includes both changes. It does not isolate completion weighting or repeat earlier model-selection experiments.

July–August is the validation window. September–October is the test window. A relevant song was unheard before the cutoff and played to at least 80% completion in the following window. Precision divides hits by K, even for short lists. Recall and binary NDCG use the distinct relevant songs. Quality metrics are averaged equally across users with relevant songs. Other users are counted separately.

Coverage and list length include all users. Coverage divides distinct recommended songs by the full catalog size. Full-list rate measures requests returning K songs. Mean returned is the average list length. Lists can be shorter when fewer unheard songs remain. Empty groups have N/A rates, and an empty catalog has N/A coverage.

## Validation

History before 2026-07-01T00:00:00+00:00. Future activity before 2026-09-01T00:00:00+00:00.

| Group | Method | Eligible / users | Hits@10 | Precision@10 | Recall@10 | NDCG@10 |
|---|---|---:|---:|---:|---:|---:|
| all | popularity | 92 / 100 | 2 | 0.2174% | 0.0516% | 0.2362% |
| all | genre_before | 92 / 100 | 6 | 0.6522% | 0.1295% | 0.7126% |
| all | genre_after | 92 / 100 | 7 | 0.7609% | 0.1553% | 0.8051% |
| warm | popularity | 92 / 93 | 2 | 0.2174% | 0.0516% | 0.2362% |
| warm | genre_before | 92 / 93 | 6 | 0.6522% | 0.1295% | 0.7126% |
| warm | genre_after | 92 / 93 | 7 | 0.7609% | 0.1553% | 0.8051% |
| cold_start | popularity | 0 / 7 | 0 | N/A | N/A | N/A |
| cold_start | genre_before | 0 / 7 | 0 | N/A | N/A | N/A |
| cold_start | genre_after | 0 / 7 | 0 | N/A | N/A | N/A |

Catalog denominator: 28,352 songs. Quality excludes users without relevant targets.

| Group | Method | Requests | Distinct songs | Catalog coverage | Full-list rate | Mean returned |
|---|---|---:|---:|---:|---:|---:|
| all | popularity | 100 | 11 | 0.0388% | 100.00% | 10.00 |
| all | genre_before | 100 | 71 | 0.2504% | 100.00% | 10.00 |
| all | genre_after | 100 | 71 | 0.2504% | 100.00% | 10.00 |
| warm | popularity | 93 | 11 | 0.0388% | 100.00% | 10.00 |
| warm | genre_before | 93 | 61 | 0.2152% | 100.00% | 10.00 |
| warm | genre_after | 93 | 61 | 0.2152% | 100.00% | 10.00 |
| cold_start | popularity | 7 | 10 | 0.0353% | 100.00% | 10.00 |
| cold_start | genre_before | 7 | 10 | 0.0353% | 100.00% | 10.00 |
| cold_start | genre_after | 7 | 10 | 0.0353% | 100.00% | 10.00 |

## Test

History before 2026-09-01T00:00:00+00:00. Future activity before 2026-11-01T00:00:00+00:00.

| Group | Method | Eligible / users | Hits@10 | Precision@10 | Recall@10 | NDCG@10 |
|---|---|---:|---:|---:|---:|---:|
| all | popularity | 93 / 100 | 2 | 0.2151% | 0.0765% | 0.2203% |
| all | genre_before | 93 / 100 | 2 | 0.2151% | 0.0645% | 0.2203% |
| all | genre_after | 93 / 100 | 2 | 0.2151% | 0.0645% | 0.2203% |
| warm | popularity | 92 / 94 | 2 | 0.2174% | 0.0773% | 0.2226% |
| warm | genre_before | 92 / 94 | 2 | 0.2174% | 0.0652% | 0.2226% |
| warm | genre_after | 92 / 94 | 2 | 0.2174% | 0.0652% | 0.2226% |
| cold_start | popularity | 1 / 6 | 0 | 0.0000% | 0.0000% | 0.0000% |
| cold_start | genre_before | 1 / 6 | 0 | 0.0000% | 0.0000% | 0.0000% |
| cold_start | genre_after | 1 / 6 | 0 | 0.0000% | 0.0000% | 0.0000% |

Catalog denominator: 28,352 songs. Quality excludes users without relevant targets.

| Group | Method | Requests | Distinct songs | Catalog coverage | Full-list rate | Mean returned |
|---|---|---:|---:|---:|---:|---:|
| all | popularity | 100 | 11 | 0.0388% | 100.00% | 10.00 |
| all | genre_before | 100 | 76 | 0.2681% | 100.00% | 10.00 |
| all | genre_after | 100 | 76 | 0.2681% | 100.00% | 10.00 |
| warm | popularity | 94 | 11 | 0.0388% | 100.00% | 10.00 |
| warm | genre_before | 94 | 66 | 0.2328% | 100.00% | 10.00 |
| warm | genre_after | 94 | 66 | 0.2328% | 100.00% | 10.00 |
| cold_start | popularity | 6 | 10 | 0.0353% | 100.00% | 10.00 |
| cold_start | genre_before | 6 | 10 | 0.0353% | 100.00% | 10.00 |
| cold_start | genre_after | 6 | 10 | 0.0353% | 100.00% | 10.00 |

## Limits

- This small synthetic sample has few exact-song hits. It does not establish statistical significance or real-user satisfaction.
- We inspected the test period during development, so this rerun checks changes against known data.
- The generator repeats randomly chosen favorites. Previously heard favorites are excluded from discovery targets.
- Catalog popularity comes from one snapshot. Historical popularity scores are unavailable.
- Likes are excluded because initial likes use the whole generation period and could reveal future activity.
- JSON results contain input/query fingerprints and each user's targets and rankings, without connection credentials.
