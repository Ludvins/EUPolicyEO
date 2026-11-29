"""Compare archived retrieval on the same records, changing one component at a time."""

import argparse
import platform
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from time import perf_counter

import numpy as np
from tokenizers import Tokenizer

from eupolicyeo.bundle import CORPORA
from eupolicyeo.discovery import DiscoveryIndex, passages, token_spans
from eupolicyeo.encoder import MAX_TOKENS, MODEL, REVISION, Encoder
from eupolicyeo.measurements import catalogue_measurements
from eupolicyeo.publication import validate
from eupolicyeo.retrieval import hydrate
from eupolicyeo.schemas import SearchQuery
from eupolicyeo.settings import artifacts
from eupolicyeo.storage import digest, file_hash, json_bytes, read_json, snapshot_dir, write_json

E5_MODEL = "intfloat/multilingual-e5-small"
E5_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
E5_HASHES = {
    "model.onnx": "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
}
PROTOCOL = Path(__file__).with_name("policy_product_targets.json")
DIAGNOSTICS = Path(__file__).with_name("holdout_queries.json")


class E5Encoder(Encoder):
    def encode(self, texts: list[str]) -> np.ndarray:
        return super().encode(["passage: " + text for text in texts])

    def encode_query(self, text: str) -> np.ndarray:
        return super().encode(["query: " + text])[0]


def known_rank(result: dict, targets: set[str]) -> int | None:
    return next((i for i, item in enumerate(result["results"], 1) if item["id"] in targets), None)


def compare(release: Path, *, threads: int, batch: int) -> dict:
    manifest = validate(release)
    cases = read_json(PROTOCOL)
    if manifest["parent_snapshot_id"] != cases["snapshot"]:
        raise ValueError(
            "The benchmark requires the snapshot named in its frozen known-target file"
        )
    root = snapshot_dir(cases["snapshot"])
    measures = catalogue_measurements(root)
    encoders = artifacts() / "encoders"
    mini = Encoder(encoders / REVISION, threads, batch)
    e5 = E5Encoder(encoders / E5_REVISION, threads, batch, artifact_hashes=E5_HASHES)
    tokenizer = Tokenizer.from_file(str(encoders / REVISION / "tokenizer.json"))
    e5_tokenizer = Tokenizer.from_file(str(encoders / E5_REVISION / "tokenizer.json"))
    results = defaultdict(dict)
    build = defaultdict(dict)
    timings = defaultdict(list)
    diagnostics = defaultdict(dict)
    for corpus, filename in CORPORA.items():
        candidate_ids = [row["id"] for row in read_json(release / f"{filename}.json")]
        archived = {row.id: row for row in hydrate(read_json(root / f"{filename}.json"), corpus)}
        records = [archived[identifier] for identifier in candidate_ids]
        words = passages(records, measures)
        tokens = passages(records, measures, split=lambda text: token_spans(text, tokenizer))
        target_queries = [row for row in cases["cases"] if row["corpus"] == corpus]
        diagnostic_queries = [
            row for row in read_json(DIAGNOSTICS)["queries"] if row["corpus"] == corpus
        ]
        for label, encoder, chunks, tk, prefix in (
            ("word_minilm", mini, words, tokenizer, ""),
            ("token_minilm", mini, tokens, tokenizer, ""),
            ("token_e5", e5, tokens, e5_tokenizer, "passage: "),
        ):
            token_counts = np.fromiter(
                (len(item.ids) for item in tk.encode_batch([prefix + row.text for row in chunks])),
                dtype=int,
            )
            start = perf_counter()
            index = DiscoveryIndex(records, measures, encoder, prepared=chunks)
            build[label][corpus] = {
                "records": len(records),
                "passages": len(chunks),
                "passage_sha256": digest(json_bytes([asdict(chunk) for chunk in chunks])),
                "vectors_bytes": index.vectors.nbytes,
                "passages_over_encoder_limit": int((token_counts > MAX_TOKENS).sum()),
                "build_seconds": round(perf_counter() - start, 4),
            }
            # Warm the session with a real query before reporting timings.
            index.search(SearchQuery(query=target_queries[0]["query"], corpus=corpus))
            for row in [*target_queries, *diagnostic_queries]:
                request = SearchQuery(
                    query=row["query"],
                    corpus=corpus,
                    top_k=50,
                    **row.get("filters", {}),
                )
                start = perf_counter()
                result = index.search(request)
                timings[label].append((perf_counter() - start) * 1000)
                best = result["results"][:5]
                if "target_prefix" in row:
                    prefix_id = row["target_prefix"]
                    targets = {
                        identifier
                        for identifier in candidate_ids
                        if identifier == prefix_id or identifier.startswith(prefix_id + "_")
                    }
                    if not targets:
                        raise ValueError(f"No real indexed target for {row['id']}")
                    results[label][row["id"]] = {
                        "rank": known_rank(result, targets),
                        "targets": sorted(targets),
                        "top_five": best,
                    }
                else:
                    diagnostics[label][row["id"]] = {
                        "control": row.get("control"),
                        "returned": len(result["results"]),
                        "top_five": best,
                    }
            del index
            print(f"{label} {corpus}: {build[label][corpus]}", flush=True)
    summary = {}
    for label, rows in results.items():
        ranks = [row["rank"] for row in rows.values()]
        summary[label] = {
            **{
                f"hit_at_{k}": sum(rank is not None and rank <= k for rank in ranks)
                for k in (1, 5, 10, 50)
            },
            "known_mrr_at_50": mean(1 / rank if rank else 0 for rank in ranks),
            "warm_search_p95_ms": float(np.percentile(timings[label], 95)),
            "timed_queries": len(timings[label]),
            "build_seconds": sum(row["build_seconds"] for row in build[label].values()),
        }
    return {
        "protocol": cases["id"],
        "scope": cases["scope"]
        + " Free-text diagnostic results contain no new relevance judgments.",
        "at": datetime.now(UTC).isoformat(),
        "snapshot": cases["snapshot"],
        "release_id_for_id_selection": manifest["release_id"],
        "targets_sha256": file_hash(PROTOCOL),
        "diagnostics_sha256": file_hash(DIAGNOSTICS),
        "archived_source_sha256": {
            name: file_hash(root / name)
            for name in ("manifest.json", "collections.json", "projects.json")
        },
        "encoder": {
            "minilm": {"model": MODEL, "revision": REVISION},
            "e5": {"model": E5_MODEL, "revision": E5_REVISION, "files": E5_HASHES},
        },
        "environment": {
            "threads": threads,
            "batch": batch,
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "target_queries": len(cases["cases"]),
        "summary": summary,
        "build": dict(build),
        "known_results": dict(results),
        "unjudged_diagnostics": dict(diagnostics),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release", type=Path, required=True, help="Validated release selecting the record IDs"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--batch", type=int, choices=range(1, 33), default=12)
    args = parser.parse_args()
    report = compare(args.release, threads=args.threads, batch=args.batch)
    write_json(args.output, report)
    print(report["summary"], flush=True)


if __name__ == "__main__":
    main()
