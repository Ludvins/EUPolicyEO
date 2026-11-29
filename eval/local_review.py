"""Score paired local search results against a manually reviewed candidate pool."""

import argparse
from pathlib import Path

from eupolicyeo.storage import read_json, write_json


def review(report: dict, judgments: dict) -> dict:
    topical = [case for case in report["cases"] if case["category"] == "topical"]
    controls = [case for case in report["cases"] if case["category"] == "control"]
    rows = []
    for case in topical:
        found = case["selective"]["results"][:5]
        grades = []
        for candidate in found:
            try:
                grade, reason = judgments[case["id"]][candidate["id"]]
            except KeyError as exc:
                raise ValueError(
                    f"Missing judgment for {case['id']} and {candidate['id']}"
                ) from exc
            if type(grade) is not int or grade not in (0, 1, 2) or not reason.strip():
                raise ValueError(f"Invalid judgment for {case['id']} and {candidate['id']}")
            grades.append(
                {
                    "id": candidate["id"],
                    "role": candidate["role"],
                    "grade": grade,
                    "reason": reason,
                    "source_url": candidate["source_url"],
                }
            )
        rows.append({"id": case["id"], "corpus": case["corpus"], "results": grades})
    hits = [hit for row in rows for hit in row["results"]]
    return {
        "policy": report["policy"],
        "topical_questions": len(topical),
        "useful_top_three": sum(
            any(hit["grade"] >= 1 for hit in row["results"][:3]) for row in rows
        ),
        "direct_top_three": sum(
            any(hit["grade"] == 2 for hit in row["results"][:3]) for row in rows
        ),
        "reviewed_results": len(hits),
        "direct_results": sum(hit["grade"] == 2 for hit in hits),
        "supporting_results": sum(hit["grade"] == 1 for hit in hits),
        "unrelated_results": sum(hit["grade"] == 0 for hit in hits),
        "displayed_direct_results": sum(hit["role"] == "direct" for hit in hits),
        "overstated_direct_results": sum(
            hit["role"] == "direct" and hit["grade"] < 2 for hit in hits
        ),
        "controls": len(controls),
        "controls_returning_results": sum(bool(case["selective"]["results"]) for case in controls),
        "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", required=True, type=Path)
    parser.add_argument("--after", required=True, type=Path)
    parser.add_argument("--judgments", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    before, after = read_json(args.before), read_json(args.after)
    if any(before[key] != after[key] for key in ("questions_sha256", "snapshot")):
        raise ValueError("Paired runs must use identical questions and snapshot")
    judgments = read_json(args.judgments)
    result = {"before": review(before, judgments), "after": review(after, judgments)}
    write_json(args.output, {"questions_sha256": before["questions_sha256"], **result})
    for mode, summary in result.items():
        print(mode, {key: value for key, value in summary.items() if key != "cases"})


if __name__ == "__main__":
    main()
