# EUPolicyEO

EUPolicyEO connects an EU environmental monitoring requirement to Earth observation products, research evidence and a traceable assessment. The public explorer searches a versioned catalogue snapshot in the browser. The local workspace adds saved assessments, coverage checks, indicator calculation and cited evidence briefs.

## 1. Explore an Article 20 provision on GitHub Pages

1. Open the live explorer. Under **Search starting point**, select **20(1)(b) · Urban green space and tree canopy**. This fills the search from a real provision of the EU Nature Restoration Regulation. [Live explorer](https://ludvins.github.io/EUPolicyEO/) · [Article 20](https://eur-lex.europa.eu/eli/reg/2024/1991/oj/eng#art_20)
2. Choose **Hybrid search** and select **Search**. Open a **Tree Cover Density** result to inspect its documented contribution and follow the provider link.
3. Select **Assess these collections** to compare the returned EO products against your own criteria. Expand a result to see the evidence behind its rating. Catalogue bounds and dates support screening for a later coverage check.

The public site runs BM25 and MiniLM in your browser. It uses a prepared snapshot of public metadata. The analyst workflow below runs locally.

## 2. Walk through the completed Kauniainen assessment locally

From a fresh checkout with Node.js 24 installed:

```sh
npm --prefix web ci
npm --prefix web run build:workspace
npm --prefix web run preview:workspace
```

Open the completed case. The preview uses the bundled calculation and receipts and needs no local catalogue service, model server, or data download after installation. [Kauniainen preview](http://127.0.0.1:4174/workspace/?example=kauniainen)

1. **Requirement** identifies Article 20(1)(b), the Kauniainen municipal study boundary and the 2023 observation year.
2. **Evidence** links the HSY 2024 land-cover edition and the National Land Survey of Finland boundary.
3. **Coverage and measurement** shows **242.20 ha** of mapped canopy, or **40.37%** of the classified area. The source classified **over 99.99%** of the study area. QGIS independently reproduced the area calculations within a **1 m²** tolerance.
4. **Export** provides the Markdown report, calculation data, and a Qwen evidence brief with links to the measurement and QGIS receipt.

![Kauniainen workspace showing 242.20 ha of mapped canopy and an independent QGIS check](docs/images/kauniainen.png)

Coverage describes the area classified by the source data. The study boundary’s status as the formal reporting boundary and local classification accuracy remain unverified. [Read the canopy report](web/workspace/cases/kauniainen/canopy-assessment.md) · [QGIS receipt](web/workspace/cases/kauniainen/qgis-verification.json)

To create an assessment of your own or recalculate the case from the open HSY layers, use the full local workspace with Python 3.12 and uv. [Run the analyst workspace](docs/deployment.md#run-the-analyst-workspace) · [Recompute Kauniainen](docs/deployment.md#recompute-kauniainen)

## How it works

| Component | Implementation |
| --- | --- |
| Source acquisition | Python, httpx and lxml ingest CELLAR legal text, CORDIS grants, Copernicus STAC and NASA CMR metadata. Snapshots record source revisions and SHA-256 hashes. |
| Normalization and legal extraction | Pydantic, PyArrow, Parquet and DuckDB build canonical records. Extraction rules preserve verbatim legal spans and offsets. Reconciliation groups documented distributions and preserves source lineage. |
| Retrieval and ranking | BM25 supplies keyword matches. A pinned MiniLM encoder produces 384-dimensional embeddings, with cosine retrieval in NumPy and ONNX Runtime. Reciprocal rank fusion combines rankings. Local Hybrid search also checks retrieved passages against supported technical criteria and can return no good match. |
| Assessment and geospatial measurement | FastAPI and SQLite store assessments and their evidence. Copernicus item checks compare published footprints and dates. Shapely and Rasterio clip, dissolve and measure open HSY vectors in an equal-area CRS. QGIS independently checks the three areas. |
| Retrieval-augmented briefs | Ollama runs Qwen locally. The model selects from retrieved legal, product and measurement evidence. The server builds the brief from those source records and preserves the citations. The project also includes an optional LLM legal extraction workflow with exact-span checks. |
| MLOps and browser delivery | MLflow versions search bundles. Docker Compose runs the API, registry and Prometheus monitoring. GitHub Pages serves versioned data and a TypeScript/Vite app with ONNX Runtime Web inference in a worker. |

[Architecture](docs/architecture.md) · [Model card](docs/model_card.md) · [Policy assessment](docs/policy_assessment.md) · [Verification](docs/verification.md)

## Development

The repository includes a local Python API and Docker Compose stack, a separate local analyst workspace, and a static Pages build. The deployment guide covers source ingestion, model registration and promotion, offline replay, service monitoring and the approval-gated Pages release. [Deployment and release guide](docs/deployment.md)

```sh
uv sync --locked --extra geo
uv run --locked ruff check .
uv run --locked pytest -q
npm --prefix web ci
npm --prefix web test
npm --prefix web run build
npm --prefix web run build:workspace
```

## License

Original code and documentation are available under the MIT License. Third-party datasets, legal text, fonts and models retain their respective terms. [MIT License](LICENSE) · [Data sources and terms](docs/data_sources.md)
