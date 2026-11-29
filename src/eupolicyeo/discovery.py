"""Field and passage retrieval over source-linked catalogue records."""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np
from tokenizers import Tokenizer

from .encoder import Encoder
from .geometry import compatibility
from .measurements import Measurement
from .retrieval import bm25, lexical_index
from .schemas import EOCollection, SearchDocument, SearchQuery

CHUNK_WORDS = 105
CHUNK_OVERLAP = 15
POOL_SIZE = 60
FUSION_K = 60


@dataclass(frozen=True)
class Passage:
    record: int
    field: str
    text: str
    span: tuple[int, int] | None = None


def description_passages(text: str) -> Iterable[str]:
    """Pack short sentences and split exceptionally long ones with limited overlap."""
    block: list[str] = []
    count = 0
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text.strip()):
        words = sentence.split()
        if not words:
            continue
        if len(words) > CHUNK_WORDS:
            if block:
                yield " ".join(block)
                block, count = [], 0
            for start in range(0, len(words), CHUNK_WORDS - CHUNK_OVERLAP):
                yield " ".join(words[start : start + CHUNK_WORDS])
                if start + CHUNK_WORDS >= len(words):
                    break
            continue
        if count + len(words) > CHUNK_WORDS and block:
            yield " ".join(block)
            block, count = [], 0
        block.append(sentence)
        count += len(words)
    if block:
        yield " ".join(block)


def token_spans(
    text: str, tokenizer: Tokenizer, budget: int = 160, overlap: int = 24
) -> Iterable[tuple[int, int]]:
    """Keep exact offsets and split long sentences at token boundaries."""
    if not 0 <= overlap < budget:
        raise ValueError("token overlap must be smaller than the passage budget")
    offsets = tokenizer.encode(text, add_special_tokens=False).offsets
    starts = [start for start, _ in offsets]
    boundaries = sorted(
        {bisect_left(starts, match.end()) for match in re.finditer(r"(?<=[.!?])\s+|\n\s*\n", text)}
    )
    start = 0
    while start < len(offsets):
        end = min(start + budget, len(offsets))
        cut = bisect_right(boundaries, end)
        natural = boundaries[cut - 1] if cut else 0
        if end == len(offsets):
            yield offsets[start][0], offsets[end - 1][1]
            return
        if start + max(budget // 2, overlap + 1) <= natural <= end:
            yield offsets[start][0], offsets[natural - 1][1]
            start = natural
        else:
            yield offsets[start][0], offsets[end - 1][1]
            start = end - overlap


def passages(
    docs: list[SearchDocument],
    measures: dict[str, list[Measurement]],
    *,
    split: Callable[[str], Iterable[tuple[int, int]]] | None = None,
) -> list[Passage]:
    result = []
    for number, doc in enumerate(docs):
        result.append(Passage(number, "title", doc.title))
        topics = list(dict.fromkeys([*doc.keywords, *doc.discovery_terms]))
        if topics:
            result.append(Passage(number, "catalogue topics", " · ".join(topics)))
        if rows := measures.get(doc.id):
            result.append(Passage(number, rows[0].field, " · ".join(item.label for item in rows)))
        if doc.description:
            field = (
                "collection description" if isinstance(doc, EOCollection) else "project objective"
            )
            if split:
                result.extend(
                    Passage(number, field, doc.description[start:end], (start, end))
                    for start, end in split(doc.description)
                )
            else:
                result.extend(
                    Passage(number, field, part) for part in description_passages(doc.description)
                )
    return result


class DiscoveryIndex:
    def __init__(
        self,
        docs: list[SearchDocument],
        measures: dict[str, list[Measurement]],
        encoder: Encoder,
        *,
        prepared: list[Passage] | None = None,
        vectors: np.ndarray | None = None,
    ):
        self.docs = docs
        self.passages = passages(docs, measures) if prepared is None else prepared
        self.encoder = encoder
        self.lexical = lexical_index(
            [
                SearchDocument(id=str(i), title=row.text, provenance=docs[row.record].provenance)
                for i, row in enumerate(self.passages)
            ]
        )
        self.vectors = (
            encoder.encode([row.text for row in self.passages]) if vectors is None else vectors
        )

    def _pool(self, scores: Iterable[tuple[int, float]], eligible: set[int]):
        """Keep the best evidence passage per record before pooling ranks."""
        best = {}
        for passage_id, raw_score in scores:
            row = self.passages[passage_id]
            score = float(raw_score)
            previous = best.get(row.record)
            if row.record in eligible and (previous is None or score > previous[0]):
                best[row.record] = (score, passage_id)
        ranked = sorted(best, key=lambda i: (-best[i][0], self.docs[i].id))[:POOL_SIZE]
        return dict((i, best[i]) for i in ranked)

    def candidate_pools(
        self,
        request: SearchQuery,
        eligible: set[int] | None = None,
        *,
        expansions: tuple[str, ...] = (),
    ):
        if eligible is None:
            eligible = set(range(len(self.docs)))
        eligible = {
            i
            for i in eligible
            if not (
                request.strict_metadata
                and isinstance(self.docs[i], EOCollection)
                and compatibility(self.docs[i], request) == "incompatible"
            )
        }
        lexical = self._pool(bm25(self.lexical, request.query).items(), eligible)
        vector = self.encoder.encode_query(request.query)
        scores = self.vectors @ vector
        semantic = self._pool(enumerate(scores), eligible)
        fused = {}
        for ranking in (lexical, semantic):
            for index, row in enumerate(ranking, 1):
                fused[row] = fused.get(row, 0) + 1.0 / (FUSION_K + index)
        for phrase in expansions:
            for index, row in enumerate(
                self._pool(bm25(self.lexical, phrase).items(), eligible), 1
            ):
                fused[row] = fused.get(row, 0) + 0.35 / (FUSION_K + index)
        ordered = sorted(fused, key=lambda i: (-fused[i], self.docs[i].id))
        return ordered, fused, lexical, semantic, scores

    def search(self, request: SearchQuery) -> dict:
        ordered, fused, lexical, semantic, _ = self.candidate_pools(request)
        selected = ordered[: request.top_k]
        results = []
        for i in selected:
            doc = self.docs[i]
            evidence = {}
            for name, ranking in (("keyword", lexical), ("semantic", semantic)):
                if i in ranking:
                    score, passage_id = ranking[i]
                    passage = self.passages[passage_id]
                    evidence[name] = {"field": passage.field, "text": passage.text, "score": score}
                    if passage.span is not None:
                        evidence[name]["span"] = passage.span
            results.append(
                {
                    "id": doc.id,
                    "title": doc.title,
                    "source_url": doc.provenance.source_url,
                    "rank_score": fused[i],
                    "evidence": evidence,
                }
            )
        return {
            "results": results,
            "pool": {
                "keyword": [self.docs[i].id for i in lexical],
                "semantic": [self.docs[i].id for i in semantic],
            },
        }
