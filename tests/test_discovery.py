import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from eupolicyeo.discovery import CHUNK_OVERLAP, CHUNK_WORDS, description_passages, token_spans
from eupolicyeo.measurements import catalogue_measurements
from eupolicyeo.storage import file_hash, write_json


def test_passages_keep_relevant_evidence_beyond_first_encoder_input():
    words = [str(i) for i in range(CHUNK_WORDS * 2)]
    chunks = list(description_passages(" ".join(words)))
    assert all(0 < len(chunk.split()) <= CHUNK_WORDS for chunk in chunks)
    assert chunks[0].split()[-CHUNK_OVERLAP:] == chunks[1].split()[:CHUNK_OVERLAP]
    assert chunks[-1].split()[-1] == words[-1]


def test_token_chunks_preserve_exact_unicode_offsets_and_tail():
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    prose = "Réserve humide. " + " ".join(f"évidence{i}" for i in range(30))
    spans = list(token_spans(prose, tokenizer, budget=10, overlap=2))
    assert spans[0][0] == 0 and spans[-1][1] == len(prose)
    assert all(start <= previous_end for (_, previous_end), (start, _) in zip(spans, spans[1:]))
    chunks = [prose[start:end] for start, end in spans]
    assert all(len(tokenizer.encode(chunk).ids) <= 10 for chunk in chunks)
    assert chunks[-1].endswith("évidence29")


def test_public_measurement_labels_require_archived_variable_evidence(tmp_path):
    raw = tmp_path / "cdse-002.raw"
    write_json(
        raw,
        {
            "collections": [
                {
                    "id": "measurement",
                    "bands": [{"description": "Mean concentration of chlorophyll-a"}],
                },
                {"id": "uncertainty", "bands": [{"description": "Uncertainty in chlorophyll-a"}]},
                {"id": "description-only", "description": "chlorophyll-a", "bands": None},
            ]
        },
    )
    write_json(
        tmp_path / "manifest.json",
        {
            "snapshot_id": tmp_path.name,
            "status": "success",
            "pages": [{"source": "cdse", "path": raw.name, "sha256": file_hash(raw)}],
        },
    )
    terms = catalogue_measurements(tmp_path)
    assert list(terms) == ["cdse:measurement"]
    assert terms["cdse:measurement"][0].label == "chlorophyll-a concentration"
    raw.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        catalogue_measurements(tmp_path)
