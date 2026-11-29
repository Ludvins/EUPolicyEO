# Run EUPolicyEO

Choose the workflow you want to run.

- **Follow a completed assessment.** The bundled Kauniainen case opens with Node.js and shows the report, QGIS receipt and evidence brief. [Kauniainen walkthrough](../README.md#2-walk-through-the-completed-kauniainen-assessment-locally)
- **Build or repeat an assessment.** The local analyst workspace runs on Python and can calculate canopy from open HSY data. [Analyst workspace](#run-the-analyst-workspace) · [Recompute Kauniainen](#recompute-kauniainen)
- **Work on retrieval and deployment.** Use the local stack to ingest data and serve registered bundles. The static preview searches a prepared Pages release on your device. [Python and Docker stack](#run-the-python-stack) · [Static preview](#preview-the-static-explorer)

## Prerequisites

- Python 3.12 and [uv](https://docs.astral.sh/uv/) for ingestion, indexing and export.
- Docker with [Compose v2](https://docs.docker.com/compose/) for the containerized API, registry and metrics.
- Node.js 24.15.0 and npm for the static explorer. The version is pinned in [`.node-version`](../.node-version).

Run the examples from the checkout root. Commands use Bash unless marked PowerShell. A fresh checkout builds its own snapshots and release archives in the ignored `artifacts/` directory.

## Run the Python stack

### 1. Start the registry

```bash
uv sync --locked
uv run eupolicyeo doctor
docker compose config --quiet
docker compose up --build --wait mlflow
export MLFLOW_TRACKING_URI=http://127.0.0.1:5000
```

The registry stores models and SQLite state in a Docker volume. The API reads local artifacts from `./artifacts` mounted at `/data`. The container uses `http://mlflow:5000` to reach the registry.

On PowerShell, use the following environment settings and substitute `curl.exe` for `curl` in the examples. The remaining `uv`, `docker` and `npm` commands have the same arguments. Assign local PowerShell variables with `$NAME = 'value'`.

```powershell
$env:MLFLOW_TRACKING_URI = 'http://127.0.0.1:5000'
$env:PYTHONUTF8 = '1'
```

If port 5000 is occupied, set `EUPOLICYEO_MLFLOW_PORT=5002` in the shell or Compose `.env` before starting MLflow, then point the host CLI at `http://127.0.0.1:5002`. The container continues to use port 5000. Export `MLFLOW_TRACKING_URI` in the host shell for CLI commands. The checked-in [Compose configuration](../compose.yaml) binds services to loopback.

To run the stack without Docker, start MLflow in its own terminal. After registering and promoting a model, run `uv run eupolicyeo serve` in a second terminal. A host-native Prometheus can scrape `127.0.0.1:8000/metrics`.

```bash
mkdir -p artifacts/mlflow
uv run mlflow server --backend-store-uri sqlite:///artifacts/mlflow/tracking.db --serve-artifacts \
  --artifacts-destination ./artifacts/mlflow/objects --host 127.0.0.1 --port 5000 --workers 1
```

### 2. Build and register a local snapshot

The demo profile bounds the data request. Its first run fetches public source records and a pinned MiniLM encoder. The registry receives a BM25 and a dense bundle with the snapshot and build metadata.

```bash
uv run eupolicyeo fetch-encoder
uv run python scripts/demo.py --config configs/demo.yaml
```

Record the snapshot ID and the numeric BM25 and dense versions printed by the script. These are local identifiers. Use these values for `SNAPSHOT`, `BM25_VERSION` and `DENSE_VERSION` in the following examples.

For a saved [CORDIS Projects CSV ZIP](https://cordis.europa.eu/data/cordis-HORIZONprojects-csv.zip), run the demo with `--cordis-file /path/to/projects.zip`. To include the distribution revision, use the explicit `eupolicyeo ingest --cordis-file /path/to/projects.zip --cordis-revision '<Last-Modified header or release identifier>'` command. Live ingest also accepts `--cellar-file` with an official English XHTML file. The snapshot records the acquisition mode. To replay a successful saved snapshot, run `uv run python scripts/demo.py --snapshot "$SNAPSHOT"`. Use `uv run eupolicyeo ingest --offline --snapshot "$SNAPSHOT"` to replay just normalization.

### 3. Promote and inspect a model

`--allow-draft` opts into local promotion of a candidate bundle. The [model card](model_card.md) describes the evaluation protocol.

```bash
uv run eupolicyeo promote --version "$DENSE_VERSION" --reason 'Local demo candidate' --allow-draft
docker compose up --build --wait api prometheus
curl --fail http://127.0.0.1:8000/readyz
curl --fail http://127.0.0.1:8000/version
curl --fail http://127.0.0.1:8000/metrics
```

Open the [API documentation](http://127.0.0.1:8000/docs) to inspect requests and responses. Open [Prometheus](http://127.0.0.1:9090/) and query `up{job="eupolicyeo"}` after the first scrape. The verified run recorded the returned model version and metrics after promotion, rollback and an invalid request. [Run evidence](verification.md)

To switch back to the baseline, reassign the alias and restart the API.

```bash
uv run eupolicyeo promote --version "$BM25_VERSION" --reason 'Restore demo baseline' --allow-draft
docker compose restart api
docker compose up --wait api
curl --fail http://127.0.0.1:8000/version
```

For a repeatable check, use `uv run python scripts/verify_compose.py "$BM25_VERSION" "$DENSE_VERSION"` on the running Compose stack. It tests baseline → candidate → baseline, API readiness, recommendations and the Prometheus scrape. In native mode, use `uv run python scripts/verify_registry.py "$BM25_VERSION" "$DENSE_VERSION"` to run the API check on loopback port 8011.

Use the matching checkout or container when rolling back both the model bundle and the ranking code. An MLflow alias change selects the model bundle for the running API version. [Registry architecture](architecture.md#registry-api-and-metrics)

### 4. Reproduce the bounded scale run

Start with `uv run eupolicyeo ingest --config configs/benchmark.yaml` and run `normalize`, `extract`, `build-index --ranker bm25` and `benchmark --ranker bm25` with the resulting `--snapshot` on each command. `query-parquet` reports row counts and unique IDs across normalized tables.

Set `SNAPSHOT` to the ID from the completed ingest. The following request uses the bounds of the recorded inventory from snapshot `5ed3d4d678b09a79ad422601`. The two collection records must be present in the chosen snapshot.

```bash
uv run eupolicyeo ingest-granules --snapshot "$SNAPSHOT" \
  --collection cdse:sentinel-2-l2a --collection cmr:C1748066515-LPCLOUD \
  --bbox=-12,34,32,62 --start 2025-01-01T00:00:00Z --end 2025-12-31T23:59:59Z \
  --pages 5 --page-size 50
```

Register and promote a model built from the inventory's snapshot to query `GET /availability`. Pass its version as `--granule-version` to `verify_compose.py` to test the recorded inventory after baseline and candidate verification. Counts describe the inventory's bounds and caps. [Data sources and limits](data_sources.md)

## Run the analyst workspace

Install the Python and Node.js versions above and run `uv sync --locked` from the repository root. The workspace launcher builds a separate interface and serves it on loopback.

For the first run, build a starter index from the configured sources. The default profile includes the four Andalusia example collections. If programmatic CORDIS acquisition is unavailable, append `--cordis-file /path/to/projects.zip` with the official Projects ZIP.

```sh
uv run --locked python scripts/workspace.py --bootstrap
```

To reopen with existing data, pass `--snapshot <normalized-and-extracted-snapshot-id>` for a local BM25 build or `--model-version <numeric-version>` for an exact model in the running local MLflow registry. For the registry mode, set `MLFLOW_TRACKING_URI` as described above. Each mode uses the same local assessments database.

Open the workspace and select **Start an assessment**. In **Requirement**, pick a provision or try a preset, then select **Find evidence**. Open a product in **Evidence** to inspect its criteria. Expand **Hybrid search** there to find additional products or CORDIS research. Select **Save assessment** to keep the results, check items in **Coverage and measurement**, and download Markdown, criteria CSV or JSON in **Export**. The **Saved assessments** list reopens previous work. [Local workspace](http://127.0.0.1:8001/workspace/)

Choose **Open completed example** to follow the same steps for the Kauniainen tree canopy pilot. The read-only example includes the study scope, source links, measured coverage, independent QGIS check and verified downloads.

The SQLite file is `artifacts/workspace/assessments.sqlite3` by default. Use `--database` to select another file and `--port` when port 8001 is in use.

### Draft a cited evidence brief

With Ollama running on loopback and `qwen3.5:9b` installed, select **Draft evidence brief** in **Export** on a saved assessment. The server retrieves the legal excerpt, useful product evidence and unresolved criteria from that assessment. Ollama selects from those evidence IDs. The server resolves each selection to the stored text and source link. This keeps the brief traceable to the exact assessment, including the model digest. A run with no qualifying product records the gap without loading the model. The saved brief is included in the Markdown and JSON downloads.

When a selected product has a verified item footprint, the brief cites the item and its reference dates. The canopy brief records valid-pixel and measurement status separately from the Article 14(4) reporting boundary. If evidence used by the saved brief changes, select **Refresh evidence brief** to regenerate it.

The completed Kauniainen example includes an archived brief under **Export**. It uses the same local model selection with the checked calculation and QGIS receipt as its evidence. Recreate it from the analysis archive with `uv run --locked python scripts/kauniainen_canopy_brief.py <case-directory> <output-json>`.

Use `--brief-model` for another installed Ollama model, `--brief-model-digest` to pin its identity, or `--ollama-url` for a different loopback port. The first brief can take longer while the model loads. Assessment, search and export are available without Ollama. The Article 20(1)(b) brief records the evidence behind canopy and green-space screening. Use actual observations and legal urban ecosystem boundaries to calculate reported areas.

For habitat condition and trends, choose **Article 20(1)(a)**, set the restoration area and dates, and allow supporting context. The workspace labels documented land-cover and vegetation proxies as partial contributions. The brief records which area or date criteria remain unresolved and what condition or quality observations are needed to establish a trend. [Nature Restoration Regulation, Article 20](https://eur-lex.europa.eu/eli/reg/2024/1991/oj/eng#art_20)

The workspace uses the ranker and source snapshot shown in the page header. Catalogue area and dates are screening criteria. The workspace cites archived STAC item envelopes that intersect the selected area for the matched collection and annual periods. A custom area outside those sampled envelopes can still produce a conditional product lead with a coverage gap.

For a live item check, save an assessment with bounds and both dates. In **Coverage and measurement**, expand a Copernicus Data Space collection and select **Check Copernicus items**. The workspace checks the first page of item metadata for the saved bounds and dates, or one page per side for bounds crossing the antimeridian. It records matching item IDs, envelopes, observation dates and source links, and flags limited samples. The result is available when you reopen the assessment and appears in its Markdown and JSON exports, including a brief drafted earlier. Verify valid raster pixels and the reporting boundary before using the selected product.

With the local `geo` extra, use **Cascais canopy coverage, 2024** under **Try an assessment preset**. It uses the DGT CAOP 2024.1 municipality polygon as the study boundary, the full 2024 reference year, and a 10 m grid limit. After saving and checking the 10 m Tree Cover Density collection, **Meets at item level** means a single published item polygon contains the full study boundary for the entire selected period and the product passed every other selected criterion. A bounding-box overlap alone remains preliminary. Pixel coverage is measured separately from the original raster. [DGT boundary source](https://www.dgterritorio.gov.pt/carta-administrativa-oficial-de-portugal-caop-20241)

### Measure a local canopy baseline

**HSY vector canopy.** Install the `geo` extra, save an Article 20(1)(b) assessment with a WGS 84 GeoJSON polygon, and prepare a source archive for that same area. The supported HSY release is the 2024 edition from 2023 observations. If you set assessment dates, include all of 2023. [HSY land cover](https://www.hsy.fi/en/environmental-information/open-data/avoin-data---sivut/helsinki-region-land-cover-dataset/)

```sh
uv run --locked --extra geo python scripts/prepare_hsy_canopy.py study-boundary.geojson artifacts/workspace/hsy-archives/study-area
```

Under **Coverage and measurement**, select the archive in **Measure canopy from HSY land cover** and calculate. The workspace uses locally downloaded layers, checks that each WFS request covers the full polygon, and records classified area, canopy area and any unclassified area. Launch with `--hsy-archives <directory>` to use a different archive root. Preparation records the original WFS responses and checksums.

To add an independent check, download the assessment JSON and run `eval/verify_kauniainen_canopy_qgis.py <archive> --assessment <assessment-json> --output <receipt-json>` in the QGIS Python environment. The same command works for any supported HSY study polygon. Upload the receipt in **Coverage and measurement**. The workspace matches its hash to the saved result, and both Markdown and JSON include the results, methods and sources. The **Evidence brief** can cite the saved measurement and QGIS receipt.

**Copernicus raster canopy.**

1. Run `uv sync --locked --extra geo`. Start the workspace with your usual snapshot and `--rasters <directory>`. The default raster directory is `artifacts/workspace/rasters`.
2. Under **Use a GeoJSON boundary**, load a WGS 84 Polygon or MultiPolygon, enter its name and optional source link, and select a full calendar year. The polygon supplies the assessment bounds. Save the assessment and run **Check Copernicus items** on the 10 m Tree Cover Density collection.
3. Download the original GeoTIFFs from the checked Copernicus items and place each in the raster directory as `<item-id>.tif`. The Copernicus download requires an authenticated account. The workspace reads files from disk, so the calculation needs no credentials. [Copernicus data access](https://documentation.dataspace.copernicus.eu/Data/CopernicusServices/CLMS.html)
4. Select **Calculate canopy baseline**. The workspace projects the boundary onto the native equal-area 10 m grid, includes cells by their centres, and measures canopy as the sum of each valid cell's area times its canopy fraction. Zero is a valid canopy value. Missing cells count against coverage. The exports include the method, valid-pixel coverage, observation item links, boundary geometry in JSON, and source hashes.

For a single tile, `eval/verify_canopy_qgis.py` compares the workspace JSON with a QGIS zonal histogram and an independently rasterized boundary. Run it with Python in the QGIS Linux environment and pass the GeoJSON, native raster and `--compare` followed by the workspace JSON export.

### Recompute Kauniainen

With Python 3.12, uv and Node.js 24 installed, prepare the HSY archive from the bundled municipal study polygon.

```sh
uv sync --locked --extra geo
uv run --locked --extra geo python scripts/prepare_hsy_canopy.py web/workspace/cases/kauniainen/study-boundary.geojson artifacts/workspace/hsy-archives/kauniainen
uv run --locked --extra geo python scripts/workspace.py --bootstrap
```

1. In **Requirement**, select **Article 20(1)(b)** and upload `web/workspace/cases/kauniainen/study-boundary.geojson` under **Use a GeoJSON boundary**. Use January 1 through December 31, 2023, for the observation year.
2. Select **Find evidence** and **Save assessment**. In **Coverage and measurement**, choose the `kauniainen` HSY archive and select **Calculate HSY canopy**. The archived run measured 242.20 ha, or 40.37% of the classified area.
3. Download the assessment JSON in **Export**. Run the QGIS verifier described above using `artifacts/workspace/hsy-archives/kauniainen` as the archive, then attach the resulting receipt. The verifier compares canopy, classified and total area against a 1 m² tolerance. [Local workspace](http://127.0.0.1:8001/workspace/)

The prepared archive contains 14 public WFS responses. The exact source counts and hashes reflect the provider responses at retrieval time. The programme record import option above is available during workspace bootstrap. [Study polygon](../web/workspace/cases/kauniainen/study-boundary.geojson) · [Archived result](../web/workspace/cases/kauniainen/canopy-assessment.md)

### Search catalogue evidence

Run `uv run --locked eupolicyeo fetch-encoder` once, then open **Hybrid search** in the workspace. Choose EO products or research projects and describe the measurement or method you need. You can apply the assessment's area and dates to an EO search. The first search builds and verifies a passage index for the selected corpus. Subsequent launches reuse the snapshot-specific vectors from `artifacts/workspace/indexes/`.

The local search pools BM25 and MiniLM passage results and fuses their ranks. Each result shows the recognized criteria, what the catalogue documents, and the source field or excerpt used to check it. EO checks include geographic and date overlap, declared global or hemispheric coverage, measured outputs, product grid spacing, observation cadence, product version, output format, and explicit requests for point-specific time series or static files. A described input does not establish a measured output. A product can contain daily observations while its archive is refreshed less often. The workspace can estimate the area of a single recognized European country when no rectangle is supplied. Use the map for a precise area. Catalogue overlap gives collection-level evidence for area and dates. [Natural Earth country data](https://www.naturalearthdata.com/downloads/110m-cultural-vectors/)

**Direct match** indicates that the catalogue documents the recognized output and technical criteria, or the exact grant identifier. **Supporting evidence** identifies a relevant passage or a documented link between the subject and a requested method or setting. The **Related products with criterion gaps** group can show a relevant product whose metadata misses a technical criterion or leaves it undocumented. It can appear with **No good match** when the archive lacks a qualifying result. Date and area filters still apply across both groups. Project objectives describe the work the grant intended to undertake. Use project reporting to verify what was delivered. The local search recognizes selected Spanish EO phrases and displays the interpreted terms when it expands them.

For land-surface temperature, the workspace checks the delivery interval, the requested statistics, and their grouping. A ten-day product can group its statistics by hour of day or pool observations across hours. Raw hourly temperature rasters have their own delivery interval. The result card cites the catalogue field or description used for each check.

For recognized EO comparisons, additional keyword probes retrieve documented measurements or proxies using provider terminology. The evidence check determines what each product can support and gives different parts of the comparison a place ahead of repeated variants.

CORDIS search checks recognized activities and named initiatives against the project title or objective. It also checks distinctive query terms for results that rely on general text similarity. When a question separates an activity from its method, setting, purpose, or deliverable, the result card can cite an objective sentence for each clause. Unresolved clauses remain visible. For example, ocean modelling infrastructure can support the Digital Twin Ocean while leaving the biodiversity monitoring criterion undocumented.

To enable local Spanish, French and German queries, prepare the translation packages once, then launch the workspace with the same extra.

```sh
uv run --locked --extra multilingual python scripts/fetch_translation.py
uv run --locked --extra multilingual python scripts/workspace.py --snapshot <snapshot-id>
```

Add `--extra geo` to the workspace command when measuring rasters. Hybrid search shows the English search text and cites the original catalogue record or project objective. Translation runs on the local CPU. It checks that numerical values, spatial units, named instruments, formats and supported qualifiers survived. Searches with unresolved constraints ask for a rephrasing. [Argos Translate model packages](https://github.com/argosopentech/argospm-index)

Save or reopen an assessment, search **Research projects**, and read the source excerpts on a CORDIS result. Select **Pin to assessment**, add an optional note about how the finding informs the assessment, and select **Pin finding**. **Reviewed CORDIS findings** in the evidence brief shows the excerpts, grant link and note. The Markdown and JSON downloads include the pins immediately, even when the brief was drafted earlier or Ollama is offline. Each pin is stored in the assessment's local SQLite database and can be removed individually.

To add the two European Imperviousness Density collections to local Hybrid search, run one command with the published dataset DOIs. Restart the workspace to load the updated catalogue.

```sh
uv run --locked eupolicyeo import-clms --doi 10.2909/f0bcb6f0-d775-4218-bec1-13adea01ff8f --doi 10.2909/982010c7-1efa-441f-a758-7ecb20bdaac4 --product-url https://land.copernicus.eu/en/products/high-resolution-layer-imperviousness/imperviousness-density-2024
```

The importer verifies publisher and dataset identity, saves the exact DataCite responses under `artifacts/workspace/catalogue/clms/`, and adds their checksums to the local EO index identity. The product's reference year identifies the mapped year. [Copernicus product and dataset DOIs](https://land.copernicus.eu/en/products/high-resolution-layer-imperviousness/imperviousness-density-2024)

To reproduce a comparison, pass a question file with stable `id`, `corpus` and `query` entries to `eval/local_hybrid.py`. The runner uses the same index for raw and selective retrieval and records query outcomes and warm timings. A fixed set can be verified with `--expected-sha256`.

Use `eval/local_review.py` to score paired reports on the same frozen questions. The judgments file maps question IDs to record IDs, with a grade and a written reason for each pair. Use `2` for a direct answer, `1` for supporting evidence and `0` for an unrelated result. The evaluator requires a judgment for every returned record in the topical cases and reports useful top-three hits, unrelated results and overstated direct matches.

To compare the default ranking with the experimental English cross-encoder, place the pinned `tokenizer.json` and `onnx/model_quint8_avx2.onnx` in a local model directory. The script checks both hashes, reranks up to 12 admitted records on CPU, and records known-target ranks and extra latency. [Pinned cross-encoder files](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/739bce82df32cacea8ff0edf73ab49ae315e5a5f)

```sh
uv run --locked python eval/local_rerank.py \
  --snapshot 5ed3d4d678b09a79ad422601 \
  --model-directory artifacts/rerankers/739bce82df32cacea8ff0edf73ab49ae315e5a5f \
  --questions eval/policy_product_targets.json \
  --output artifacts/local-platform/rerank-comparison.json
```

### Compare local retrieval models

Use the local snapshot named in `eval/policy_product_targets.json`. Stage the v0.2.1 archive with `prepare_pages.py` as described below. The staged release selects the comparison record IDs, and the benchmark reads the fuller local source fields for those records. Run `uv run --locked eupolicyeo fetch-encoder` to cache MiniLM. Download `onnx/model.onnx` and `tokenizer.json` from the pinned E5 revision and save them as `model.onnx` and `tokenizer.json` under `artifacts/encoders/614241f622f53c4eeff9890bdc4f31cfecc418b3/`. The runner verifies both encoders' file hashes before use. [v0.2.1 release](https://github.com/Ludvins/EUPolicyEO/releases/tag/v0.2.1) · [Staging instructions](#preview-the-static-explorer) · [Pinned E5-small revision](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3)

```sh
uv run --locked python eval/workspace_retrieval.py \
  --release web/public/releases/5342194012fcb3c0c564afe0 \
  --output artifacts/local-platform/retrieval-comparison.json
```

The comparison changes passage boundaries first, then swaps the embedding model on the same token-aware passages. It reports known-target positions, index build time and warm search time on the local machine. Free-text diagnostic results are saved for later relevance review.

## Preview the static explorer

Use an exact dense registry version to generate a semantic release. Use a new output directory for each release.

```bash
uv run eupolicyeo export-pages --version "$DENSE_VERSION" --output artifacts/pages/from-registry
uv run eupolicyeo validate-pages --bundle artifacts/pages/from-registry
uv run python scripts/prepare_pages.py --bundle artifacts/pages/from-registry
npm --prefix web ci
npm --prefix web test
npm --prefix web run build
uv run python scripts/check_dist.py
npm --prefix web exec -- playwright install chromium
npm --prefix web run test:e2e
npm --prefix web run preview -- --host 127.0.0.1
```

Open the [local browser preview](http://127.0.0.1:4173/EUPolicyEO/). Keep `PAGES_BASE` consistent for the Vite build, Playwright and preview when changing the project path. If port 4173 is already occupied, set `E2E_PORT=4177` for Playwright. On PowerShell, use `$env:E2E_PORT = '4177'`. The explorer uses the staged files and runs queries in the browser.

To reproduce an approved browser release from its archive, stage the downloaded ZIP with the SHA-256 recorded for that release. Then run the npm build and preview commands above. This path needs the matching code checkout, Python and Node.

```bash
uv run python scripts/prepare_pages.py --archive /path/to/eupolicyeo-pages.zip \
  --sha256 "$ARCHIVE_SHA256" --git-revision "$(git rev-parse HEAD)"
```

To generate a lexical-only release, copy [`pages.yaml`](../configs/pages.yaml), set `include_dense: false` and pass the copy with `export-pages --config` alongside a BM25 version. For a semantic release built from a BM25 primary version, pass `--dense-version` for the dense bundle from the same snapshot.

The CI workflow runs unit tests and a browser startup smoke check from a fresh checkout. The full browser suite requires a staged release. `check_dist.py` checks the release manifest, asset hashes, build size and distribution inventory. [CI workflow](../.github/workflows/ci.yml) · [Release checks](../reports/release_checks.json)

## Publish after approval

Enable Pages with **GitHub Actions** as the source, use a protected branch and configure the `github-pages` environment to require release approval. The original code uses the MIT License, and the export carries source and model attribution. [License](../LICENSE) · [Data reuse](data_sources.md) · [GitHub Pages workflows](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)

Export and validate the bundle from a clean checkout of the intended Git commit. The exporter records the revision when it can identify a clean source checkout. Earlier unversioned archives can still be staged for local preview.

After approving a release, archive the validated bundle with the exact filename expected by the workflow. The archive command prints the release ID and the SHA-256. On PowerShell, run `Get-FileHash` on the archive to print the checksum.

```bash
PUBLISH_BUNDLE=artifacts/pages/public-release
RELEASE_ARCHIVE=artifacts/pages/release-asset/eupolicyeo-pages.zip
REPO='<owner>/<repo>'
CODE_REF='<protected-branch>'
TAG='<unique-approved-release-tag>'
CODE_SHA=$(git rev-parse HEAD)
REMOTE_SHA=$(gh api "repos/$REPO/commits/$CODE_REF" --jq .sha)
[ "$CODE_SHA" = "$REMOTE_SHA" ] || exit 1

mkdir -p "$(dirname "$RELEASE_ARCHIVE")"
uv run eupolicyeo export-pages --version "$DENSE_VERSION" --output "$PUBLISH_BUNDLE" || exit 1
uv run eupolicyeo validate-pages --bundle "$PUBLISH_BUNDLE" || exit 1
uv run python scripts/archive_pages.py "$PUBLISH_BUNDLE" "$RELEASE_ARCHIVE" --git-revision "$CODE_SHA" || exit 1

SHA=$(sha256sum "$RELEASE_ARCHIVE" | cut -d' ' -f1)
[ "$(gh api "repos/$REPO/commits/$CODE_REF" --jq .sha)" = "$CODE_SHA" ] || exit 1

gh release create "$TAG" "$RELEASE_ARCHIVE" --repo "$REPO" --target "$CODE_SHA" --title "$TAG" || exit 1
gh workflow run pages.yml --repo "$REPO" --ref "$CODE_REF" -f release_tag="$TAG" -f archive_sha256="$SHA"
gh run list --repo "$REPO" --workflow pages.yml
```

The workflow checks the release archive checksum and matches its code revision to the deployment commit. It then builds against the configured Pages base path and runs browser tests. On the deployed page, open **Dataset and methodology** to verify the release ID and model lineage. Run a new query and check the source links. Record the verified URL, date, code revision and workflow run. [Publishing workflow](../.github/workflows/pages.yml)

Use a unique tag for each approved archive. Roll back Pages by dispatching the workflow with the previous approved tag and checksum against a matching protected code ref, then verify the displayed release. To roll back locally, stage the earlier archive or bundle and build again. Local API rollback uses the MLflow alias instead.
