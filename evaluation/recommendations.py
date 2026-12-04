"""Compare recommendation methods without changing the database."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from math import log2
from pathlib import Path
from statistics import mean
from time import perf_counter

import psycopg

from db import get_connection
from queries.recommend import candidate_query


ROOT = Path(__file__).resolve().parents[1]
QUERY_FILES = {
    "popularity": "popularity_candidates.sql",
    "genre_before": "genre_baseline.sql",
    "genre_after": "genre_candidates.sql",
}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True).encode()).hexdigest()


def ranking_metrics(tracks, relevant, k=10):
    if k < 1 or len(tracks) > k or len(set(tracks)) != len(tracks):
        raise ValueError("Expected at most k unique recommendations and k > 0")
    relevant = set(relevant)
    hits = len(set(tracks) & relevant)
    ideal = sum(1 / log2(rank + 2) for rank in range(min(k, len(relevant))))
    gain = sum(1 / log2(rank + 2) for rank, track in enumerate(tracks) if track in relevant)
    return {"hits": hits, "precision": hits / k,
            "recall": hits / len(relevant) if relevant else None,
            "ndcg": gain / ideal if ideal else None}


def listening_targets(users, durations, events, cutoff, end):
    """Any prior event excludes a song. Future targets need >=80% completion."""
    seen = {uid: set() for uid in users}
    future = {uid: set() for uid in users}
    for uid, track, played, listened in events:
        if played < cutoff:
            seen[uid].add(track)
        elif played < end and listened is not None:
            observed = min(listened, (end - played).total_seconds() * 1000)
            if observed * 5 >= durations[track] * 4:
                future[uid].add(track)
    return seen, {uid: future[uid] - seen[uid] for uid in users}


def summarize(per_user, methods, catalog_tracks, k):
    """Quality uses eligible users. Coverage and list completeness use all users."""
    summary = {}
    for group, members in {
        "all": per_user,
        "warm": [row for row in per_user if not row["cold_start"]],
        "cold_start": [row for row in per_user if row["cold_start"]],
    }.items():
        eligible = [row for row in members if row["relevant_tracks"]]
        summary[group] = {}
        for method in methods:
            metrics = [row["methods"][method] for row in eligible]
            lists = [row["methods"][method]["tracks"] for row in members]
            distinct = len({track for tracks in lists for track in tracks})
            latencies = [row["methods"][method]["latency_ms"] for row in members
                         if "latency_ms" in row["methods"][method]]
            summary[group][method] = {
                "users": len(members), "eligible_users": len(eligible),
                "excluded_users": len(members) - len(eligible),
                "hits": sum(row["hits"] for row in metrics),
                **{name: mean(row[name] for row in metrics) if metrics else None
                   for name in ("precision", "recall", "ndcg")},
                "distinct_recommended_tracks": distinct,
                "catalog_coverage": distinct / catalog_tracks if members and catalog_tracks else None,
                "full_list_rate": mean(len(tracks) == k for tracks in lists) if lists else None,
                "mean_returned": mean(len(tracks) for tracks in lists) if lists else None,
                "mean_latency_ms": mean(latencies) if latencies else None,
            }
    return summary


def evaluate(conn, cutoff, end, k=10):
    if cutoff >= end or k < 1:
        raise ValueError("Expected cutoff < end and k > 0")
    users = [uid for uid, name in conn.execute("SELECT user_id,username FROM public.users ORDER BY user_id")
             if name.startswith("synthetic_v1_")]
    if not users:
        raise ValueError("No synthetic_v1 listeners found in the existing database")
    catalog = conn.execute("""SELECT s.track_id,s.duration_ms,s.track_popularity,
        array_agg(sg.genre_id ORDER BY sg.genre_id)
        FROM public.songs s LEFT JOIN public.song_genres sg USING(track_id)
        GROUP BY s.track_id ORDER BY s.track_id""").fetchall()
    durations = {row[0]: row[1] for row in catalog}
    events = conn.execute("""SELECT user_id,track_id,played_when,listened_ms
        FROM public.history WHERE user_id=ANY(%s) AND played_when < %s
        ORDER BY user_id,played_when,track_id,listened_ms""", (users, end)).fetchall()
    features = conn.execute("SELECT * FROM public.song_features ORDER BY track_id").fetchall()
    seen, targets = listening_targets(users, durations, events, cutoff, end)
    queries = {name: (ROOT / "queries" / filename).read_text() for name, filename in QUERY_FILES.items()}
    queries["audio"] = candidate_query("audio")
    per_user = []
    for uid in users:
        relevant = targets[uid]
        row = {"user_id": uid, "cold_start": not seen[uid],
               "relevant_tracks": sorted(relevant), "methods": {}}
        for method, query in queries.items():
            started = perf_counter()
            tracks = [result[0] for result in conn.execute(query, {"user_id": uid, "cutoff": cutoff, "k": k})]
            latency_ms = (perf_counter() - started) * 1000
            if seen[uid].intersection(tracks):
                raise AssertionError(f"Previously heard track returned by {method}")
            row["methods"][method] = {"tracks": tracks, "latency_ms": latency_ms,
                                      **ranking_metrics(tracks, relevant, k)}
        for method in ("genre_after", "audio"):
            if row["cold_start"] and row["methods"][method]["tracks"] != row["methods"]["popularity"]["tracks"]:
                raise AssertionError(f"Cold-start fallback changed for {method}")
        per_user.append(row)
    return {"cutoff": cutoff.isoformat(), "end_exclusive": end.isoformat(), "k": k,
            "catalog_tracks": len(catalog),
            "tracks_with_audio_features": len(features),
            "input_sha256": fingerprint({"users": users, "catalog_history_sha256": fingerprint([catalog, events, features])}),
            "query_sha256": {name: fingerprint(query) for name, query in queries.items()},
            "summary": summarize(per_user, queries, len(catalog), k), "per_user": per_user}


def markdown_report(report):
    lines = ["# Recommendation quality", "",
             "We compare popularity, the original duration-weighted genre query, the current genre query, and audio similarity. "
             "The current query counts each full listen equally, weights partial listens by completion, and splits "
             "each listen across its genre labels. It averages genre weights for each candidate and fills remaining "
             "spots with popular unheard songs. It counts only listening time before the cutoff. "
             "Audio similarity (audio_v2) counts each positive or unknown-duration play once across all genres. "
             "It selects the three normalized features with the lowest sample standard deviation and sums "
             "absolute differences from their means divided by their standard deviations. For a constant feature, "
             "it uses the absolute difference directly. Audio scores are 2 + 1 / (1 + distance), so smaller distances rank higher. "
             "Fewer than two plays with audio features use the genre or popularity fallback. Songs without features fill remaining places. "
             "This comparison does not isolate individual changes or repeat earlier model-selection experiments.", "",
             "July–August is the validation window. September–October is the test window. A relevant song was "
             "unheard before the cutoff and played to at least 80% completion before the following window ends. "
             "Precision divides hits by K, even for short lists. Recall and binary NDCG use the distinct relevant songs. "
             "Quality metrics are averaged equally across users with relevant songs. Other users are counted separately.", "",
             "Coverage and list length include all users. Coverage divides distinct recommended songs by the full "
             "catalog size. Full-list rate measures requests returning K songs. Mean returned is the average list length. "
             "Lists can be shorter when fewer unheard songs remain. Empty groups have N/A rates, and an empty catalog "
             "has N/A coverage.", ""]
    for phase in ("validation", "test"):
        result = report[phase]
        k = result["k"]
        lines += [f"## {phase.title()}", "", f"History before {result['cutoff']}. Future activity before {result['end_exclusive']}.", "",
                  f"| Group | Method | Eligible / users | Hits@{k} | Precision@{k} | Recall@{k} | NDCG@{k} |",
                  "|---|---|---:|---:|---:|---:|---:|"]
        for group, methods in result["summary"].items():
            for method, values in methods.items():
                percentages = ["N/A" if values[key] is None else f"{values[key]:.4%}" for key in ("precision", "recall", "ndcg")]
                lines.append(f"| {group} | {method} | {values['eligible_users']} / {values['users']} | {values['hits']} | " + " | ".join(percentages) + " |")
        lines += ["", f"Catalog denominator: {result['catalog_tracks']:,} songs. Quality excludes users without relevant targets.", "",
                  "| Group | Method | Requests | Distinct songs | Catalog coverage | Full-list rate | Mean returned |",
                  "|---|---|---:|---:|---:|---:|---:|"]
        for group, methods in result["summary"].items():
            for method, values in methods.items():
                coverage = "N/A" if values["catalog_coverage"] is None else f"{values['catalog_coverage']:.4%}"
                full = "N/A" if values["full_list_rate"] is None else f"{values['full_list_rate']:.2%}"
                returned = "N/A" if values["mean_returned"] is None else f"{values['mean_returned']:.2f}"
                lines.append(f"| {group} | {method} | {values['users']} | {values['distinct_recommended_tracks']} | {coverage} | {full} | {returned} |")
        lines.append("")
        lines += ["| Method | Mean query time (ms) |", "|---|---:|"]
        for method, values in result["summary"]["all"].items():
            latency = values.get("mean_latency_ms")
            lines.append(f"| {method} | {'N/A' if latency is None else f'{latency:.2f}'} |")
        lines.append("")
    lines += ["## Limits", "",
              "- This small synthetic sample has few exact-song hits. It does not establish statistical significance or real-user satisfaction.",
              "- We inspected the test period during development, so this rerun checks changes against known data.",
              "- The generator repeats randomly chosen favorites. Previously heard favorites are excluded from discovery targets.",
              "- Catalog popularity comes from one snapshot. Historical popularity scores are unavailable.",
              "- Audio features use fixed scales. Loudness maps -60 to 5 dB onto 0 to 1, and tempo maps 0 to 300 BPM onto 0 to 1.",
              "- Query times include client fetch time in one sequential run. They are descriptive, not a controlled latency benchmark.",
              "- Evaluation uses synthetic listeners. Last.fm imports are not evidence of recommendation quality or exact listening duration.",
              "- Likes are excluded because initial likes use the whole generation period and could reveal future activity.",
              "- JSON results contain input/query fingerprints and each user's targets and rankings, without connection credentials.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", help="Read-only connection (default: DATABASE_URL/.env)")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation/results/recommendation_quality.json")
    args = parser.parse_args()
    connection = psycopg.connect(args.database_url, connect_timeout=15) if args.database_url else get_connection(read_only=True)
    with connection as conn:
        conn.read_only = True
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.execute("SET LOCAL statement_timeout = '60s'")
        report = {"model": "genre_v3_and_audio_v2", "server_version": conn.info.server_version}
        for phase, cutoff, end in [("validation", "2026-07-01", "2026-09-01"), ("test", "2026-09-01", "2026-11-01")]:
            report[phase] = evaluate(conn, datetime.fromisoformat(cutoff).replace(tzinfo=timezone.utc),
                                     datetime.fromisoformat(end).replace(tzinfo=timezone.utc), args.k)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    args.output.with_suffix(".md").write_text(markdown_report(report))
    print(f"Saved {args.output} and its Markdown summary. Database unchanged.")


if __name__ == "__main__":
    main()
