"""Replay raw and selective local hybrid retrieval on fixed question files."""

import argparse
import platform
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

import numpy as np

from eupolicyeo.local_index import LocalIndexes
from eupolicyeo.local_search import POLICY, SelectiveHybrid
from eupolicyeo.schemas import SearchQuery
from eupolicyeo.storage import file_hash, read_json, write_json


def compare(
    snapshot: str,
    questions: Path,
    expected_sha256: str | None,
    *,
    include_local_catalogue: bool = True,
) -> dict:
    question_hash = file_hash(questions)
    if expected_sha256 and question_hash != expected_sha256.lower():
        raise ValueError("Frozen questions do not match the declared checksum")
    protocol = read_json(questions)
    if protocol.get("snapshot", snapshot) != snapshot:
        raise ValueError("Known targets were defined against another snapshot")
    cases = protocol.get("queries", protocol.get("cases", []))
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Question IDs must be present and unique")

    indexes = LocalIndexes(snapshot, include_local_catalogue=include_local_catalogue)
    engines = {corpus: SelectiveHybrid(indexes.get(corpus)) for corpus in ("eo", "projects")}
    rows = []
    for corpus, engine in engines.items():
        index = engine.index
        warmup = SearchQuery(corpus=corpus, query=index.docs[0].title[:2000], top_k=1)
        index.search(warmup)
        engine.search(warmup)

    for case in cases:
        request = SearchQuery(
            query=case["query"], corpus=case["corpus"], top_k=5, **case.get("filters", {})
        )
        engine = engines[request.corpus]
        started = perf_counter()
        baseline = engine.index.search(request)["results"]
        prior_ms = (perf_counter() - started) * 1000
        started = perf_counter()
        selective = engine.search(request)
        selected_ms = (perf_counter() - started) * 1000
        row = {
            "id": case["id"],
            "query": request.query,
            "corpus": request.corpus,
            "category": case.get("category", "known_target"),
            "baseline": baseline,
            "selective": selective,
            "baseline_ms": round(prior_ms, 4),
            "selective_ms": round(selected_ms, 4),
        }
        if prefix := case.get("target_prefix"):
            targets = {
                doc.id
                for doc in engine.index.docs
                if doc.id == prefix or doc.id.startswith(prefix + "_")
            }
            if not targets:
                raise ValueError(f"Archived known target is missing for {case['id']}")
            row["known_target_ids"] = sorted(targets)
            for label, results in (("baseline", baseline), ("selective", selective["results"])):
                row[label + "_target_rank"] = next(
                    (i for i, item in enumerate(results, 1) if item["id"] in targets),
                    None,
                )
        rows.append(row)
        print(
            f"{case['id']} {request.corpus}: {len(baseline)} to {len(selective['results'])}"
            + (f" ({selective['reason']})" if selective["reason"] else ""),
            flush=True,
        )

    groups = {}
    for group in ("control", "topical", "known_target"):
        subset = [row for row in rows if row["category"] == group]
        if subset:
            groups[group] = {
                "count": len(subset),
                "baseline_answered": sum(bool(row["baseline"]) for row in subset),
                "selective_answered": sum(bool(row["selective"]["results"]) for row in subset),
                "selective_no_match_by_reason": dict(
                    Counter(
                        row["selective"]["reason"] for row in subset if row["selective"]["reason"]
                    )
                ),
                "by_corpus": {
                    corpus: {
                        "questions": sum(row["corpus"] == corpus for row in subset),
                        "selective_answered": sum(
                            row["corpus"] == corpus and bool(row["selective"]["results"])
                            for row in subset
                        ),
                    }
                    for corpus in engines
                },
            }
        if subset and group == "known_target":
            for label in ("baseline", "selective"):
                groups[group][label + "_hit_at_5"] = sum(
                    bool(row[label + "_target_rank"]) for row in subset
                )
                groups[group][label + "_hit_at_1"] = sum(
                    row[label + "_target_rank"] == 1 for row in subset
                )

    from eupolicyeo import local_search

    return {
        "protocol": protocol["id"],
        "questions_sha256": question_hash,
        "snapshot": snapshot,
        "policy": POLICY,
        "policy_files": {
            name: file_hash(Path(local_search.__file__).with_name(name))
            for name in (
                "discovery.py",
                "local_search.py",
                "local_cadence.py",
                "local_evidence.py",
                "local_regions.json",
                "measurements.py",
            )
        },
        "evaluated_at": datetime.now(UTC).isoformat(),
        "environment": {"python": platform.python_version(), "platform": platform.platform()},
        "indexes": {corpus: engine.index.manifest for corpus, engine in engines.items()},
        "scope": (
            "Baseline and selective searches use identical source passages and MiniLM vectors. "
            "Control outcomes are descriptive. Topical candidates were not assigned relevance labels."
        ),
        "summary": groups,
        "warm_p95_ms": {
            label: float(np.percentile([row[label + "_ms"] for row in rows], 95))
            for label in ("baseline", "selective")
        },
        "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--without-local-catalogue", action="store_true")
    args = parser.parse_args()
    report = compare(
        args.snapshot,
        args.questions,
        args.expected_sha256,
        include_local_catalogue=not args.without_local_catalogue,
    )
    write_json(args.output, report)
    print(report["summary"], flush=True)


if __name__ == "__main__":
    main()
