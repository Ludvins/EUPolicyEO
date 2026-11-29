"""Compare a CPU cross-encoder with evidence-ranked local Hybrid search."""

import argparse
from pathlib import Path
from time import perf_counter

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from eupolicyeo.local_index import LocalIndexes
from eupolicyeo.local_search import POLICY, SelectiveHybrid
from eupolicyeo.schemas import SearchQuery
from eupolicyeo.storage import file_hash, read_json, write_json

MODEL = "cross-encoder/ms-marco-MiniLM-L6-v2"
REVISION = "739bce82df32cacea8ff0edf73ab49ae315e5a5f"
HASHES = {
    "onnx/model_quint8_avx2.onnx": "c80a8b34256ea453093d612e3ac48d3d965a0c0a48c7906709af8b8e28461bf9",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}
POOL = 12


class CrossEncoder:
    def __init__(self, directory: Path):
        if any(file_hash(directory / asset) != sha for asset, sha in HASHES.items()):
            raise ValueError("Cross-encoder assets do not match the pinned revision")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            directory / "onnx/model_quint8_avx2.onnx",
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.inputs = [value.name for value in self.session.get_inputs()]
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=192)
        self.tokenizer.enable_padding()

    def rank(self, query: str, candidates: list[dict]) -> list[dict]:
        if len(candidates) < 2:
            return candidates
        texts = [
            (
                query,
                row["title"]
                if row["evidence"]["field"] == "title"
                else row["title"] + "\n" + row["evidence"]["text"],
            )
            for row in candidates
        ]
        tokens = self.tokenizer.encode_batch(texts)
        available = {
            "input_ids": [token.ids for token in tokens],
            "attention_mask": [token.attention_mask for token in tokens],
            "token_type_ids": [token.type_ids for token in tokens],
        }
        scores = self.session.run(
            None, {name: np.asarray(available[name], dtype=np.int64) for name in self.inputs}
        )[0].reshape(-1)
        if scores.shape != (len(candidates),) or not np.isfinite(scores).all():
            raise ValueError("Cross-encoder returned invalid scores")
        ranked = sorted(
            zip(candidates, scores, strict=True),
            key=lambda pair: (pair[0]["role"] != "direct", -pair[1]),
        )
        return [row for row, _ in ranked]


def run(snapshot: str, question_files: list[Path], reranker: CrossEncoder) -> dict:
    indexes = LocalIndexes(snapshot)
    engines = {corpus: SelectiveHybrid(indexes.get(corpus)) for corpus in ("eo", "projects")}
    rows = []
    reranker.rank(
        "Water temperature",
        [
            {"title": title, "role": "direct", "evidence": {"field": "title"}}
            for title in ("Lake surface temperature", "Forest biomass")
        ],
    )
    for file in question_files:
        protocol = read_json(file)
        for case in protocol.get("queries", protocol.get("cases", [])):
            query = SearchQuery(
                query=case["query"], corpus=case["corpus"], top_k=POOL, **case.get("filters", {})
            )
            start = perf_counter()
            search = engines[query.corpus].search(query)
            retrieved = (perf_counter() - start) * 1000
            candidates = search["results"]
            start = perf_counter()
            reranked = reranker.rank(search.get("interpreted_query", query.query), candidates)
            rerank_ms = (perf_counter() - start) * 1000
            rows.append(
                {
                    "id": case["id"],
                    "corpus": query.corpus,
                    "target_prefix": case.get("target_prefix"),
                    "search_ms": round(retrieved, 3),
                    "rerank_ms": round(rerank_ms, 3),
                    "eligible": len(candidates),
                    "evidence_first": [row["id"] for row in candidates[:5]],
                    "cross_encoder": [row["id"] for row in reranked[:5]],
                }
            )
    known = [row for row in rows if row["target_prefix"]]
    if not known:
        raise ValueError("Include at least one query with a known target")
    reranked_times = [row["rerank_ms"] for row in rows if row["eligible"] > 1]
    summary = {}
    for mode in ("evidence_first", "cross_encoder"):
        ranks = [
            next(
                (
                    rank
                    for rank, identifier in enumerate(row[mode], 1)
                    if identifier == (target := row["target_prefix"])
                    or identifier.startswith(target + "_")
                ),
                None,
            )
            for row in known
        ]
        summary[mode] = {
            "top_1": ranks.count(1),
            "top_5": sum(rank is not None for rank in ranks),
            "mrr_at_5": float(np.mean([1 / rank if rank else 0 for rank in ranks])),
        }
    return {
        "snapshot": snapshot,
        "policy": POLICY,
        "model": MODEL,
        "revision": REVISION,
        "files": HASHES,
        "questions": {file.name: file_hash(file) for file in question_files},
        "cases": rows,
        "known_targets": len(known),
        "summary": summary,
        "rerank_p95_ms_when_used": float(np.percentile(reranked_times, 95))
        if reranked_times
        else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--model-directory", required=True, type=Path)
    parser.add_argument("--questions", action="append", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = run(args.snapshot, args.questions, CrossEncoder(args.model_directory))
    write_json(args.output, report)
    print(report["summary"], flush=True)


if __name__ == "__main__":
    main()
