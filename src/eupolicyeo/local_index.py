"""Snapshot-bound passage indexes for the workstation search service."""

import shutil
from dataclasses import asdict
from pathlib import Path
from tempfile import mkdtemp
from threading import Lock
from time import perf_counter

import numpy as np

from .bundle import CORPORA
from .discovery import DiscoveryIndex, passages
from .encoder import DIMENSION, PINNED_HASHES, REVISION, Encoder
from .local_catalogue import local_collections
from .measurements import catalogue_measurements
from .retrieval import hydrate
from .schemas import Corpus
from .settings import artifacts
from .storage import digest, file_hash, json_bytes, read_json, snapshot_dir, write_json


class LocalIndexes:
    def __init__(self, snapshot: str, *, include_local_catalogue: bool = True):
        self.snapshot = snapshot
        self.include_local_catalogue = include_local_catalogue
        self._lock = Lock()
        self._indexes: dict[Corpus, DiscoveryIndex] = {}

    def get(self, corpus: Corpus) -> DiscoveryIndex:
        with self._lock:
            if corpus not in self._indexes:
                self._indexes[corpus] = self._build(corpus)
            return self._indexes[corpus]

    def _build(self, corpus: Corpus) -> DiscoveryIndex:
        if not hasattr(self, "_encoder"):
            self._encoder = Encoder(artifacts() / "encoders" / REVISION, threads=4, batch=12)
            self._measurements = catalogue_measurements(snapshot_dir(self.snapshot))
        path = snapshot_dir(self.snapshot) / f"{CORPORA[corpus]}.json"
        docs = hydrate(read_json(path), corpus)
        supplements = (
            local_collections(self.snapshot)
            if corpus == "eo" and self.include_local_catalogue
            else []
        )
        if {doc.id for doc in docs} & {doc.id for doc in supplements}:
            raise ValueError("Local catalogue duplicates a base snapshot record")
        docs.extend(supplements)
        prepared = passages(docs, self._measurements)
        lineage = {
            "snapshot": self.snapshot,
            "corpus": corpus,
            "encoder_revision": REVISION,
            "encoder_files": PINNED_HASHES,
            "source_sha256": file_hash(path),
            "passages_sha256": digest(json_bytes([asdict(row) for row in prepared])),
            "encoder_sha256": file_hash(Path(__file__).with_name("encoder.py")),
        }
        if supplements:
            lineage["local_catalogue"] = {row.id: row.provenance.raw_sha256 for row in supplements}
        identity = digest(json_bytes(lineage))[:24]
        parent = artifacts() / "workspace" / "indexes" / self.snapshot
        destination = parent / identity
        built = False
        if not destination.exists():
            parent.mkdir(parents=True, exist_ok=True)
            stage = Path(mkdtemp(dir=parent, prefix=".index-"))
            try:
                print(
                    f"Building {corpus} passage vectors for snapshot {self.snapshot}…", flush=True
                )
                started = perf_counter()
                vectors = self._encoder.encode([row.text for row in prepared])
                np.save(stage / "vectors.npy", vectors, allow_pickle=False)
                write_json(
                    stage / "manifest.json",
                    {
                        **lineage,
                        "id": identity,
                        "records": len(docs),
                        "passages": len(prepared),
                        "vectors_sha256": file_hash(stage / "vectors.npy"),
                        "encode_seconds": round(perf_counter() - started, 4),
                    },
                )
                try:
                    stage.rename(destination)
                    built = True
                except OSError:
                    if not destination.is_dir():
                        raise
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
        manifest = read_json(destination / "manifest.json")
        if (
            any(manifest.get(key) != value for key, value in lineage.items())
            or manifest.get("id") != identity
        ):
            raise ValueError("Local passage index manifest does not match its source or encoder")
        path = destination / "vectors.npy"
        if file_hash(path) != manifest.get("vectors_sha256"):
            raise ValueError("Local passage index vector checksum failed")
        vectors = np.load(path, allow_pickle=False, mmap_mode="r")
        if (
            vectors.dtype != np.float32
            or vectors.shape != (len(prepared), DIMENSION)
            or not np.isfinite(vectors).all()
            or not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5)
        ):
            raise ValueError("Local passage index vectors do not match the passage array")
        index = DiscoveryIndex(
            docs, self._measurements, self._encoder, prepared=prepared, vectors=vectors
        )
        index.manifest = {**manifest, "built": built}
        return index
