"""Build and open the loopback-only analyst workspace."""

import argparse
import shutil
import subprocess
from functools import partial
from pathlib import Path

import uvicorn

from eupolicyeo.api import create_app
from eupolicyeo.bundle import build
from eupolicyeo.generation import DEFAULT_MODEL, DEFAULT_OLLAMA_URL, Ollama
from eupolicyeo.registry import load
from eupolicyeo.settings import Config, artifacts

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--model-version", help="Exact version from the local MLflow registry")
    source.add_argument("--snapshot", help="Use an already normalized and extracted local snapshot")
    source.add_argument(
        "--bootstrap", action="store_true", help="Acquire and build the default snapshot"
    )
    parser.add_argument(
        "--cordis-file", type=Path, help="Use this official CORDIS ZIP with --bootstrap"
    )
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--brief-model", default=DEFAULT_MODEL)
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL)
    parser.add_argument("--brief-model-digest")
    parser.add_argument(
        "--database", type=Path, default=artifacts() / "workspace" / "assessments.sqlite3"
    )
    parser.add_argument(
        "--rasters", type=Path, help="Directory with native Copernicus GeoTIFF tiles"
    )
    parser.add_argument(
        "--hsy-archives", type=Path, help="Directory containing prepared HSY study archives"
    )
    args = parser.parse_args()
    if args.cordis_file and not args.bootstrap:
        parser.error("--cordis-file requires --bootstrap")
    if args.model_version and not args.model_version.isdecimal():
        parser.error("--model-version requires an exact numeric version")
    npm = shutil.which("npm")
    if not npm:
        parser.error("Install the repository's Node.js version before starting the workspace")
    web = ROOT / "web"
    if not (web / "node_modules" / "vite" / "package.json").is_file():
        subprocess.run([npm, "ci"], cwd=web, check=True)
    subprocess.run([npm, "run", "build:workspace"], cwd=web, check=True)

    snapshot = args.snapshot
    if args.bootstrap:
        from eupolicyeo.normalization import normalize
        from eupolicyeo.requirements import extract_snapshot
        from eupolicyeo.sources import ingest

        acquired = ingest(Config.read(ROOT / "configs" / "demo.yaml"), cordis_file=args.cordis_file)
        if acquired.status != "success":
            parser.exit(
                1, f"Source acquisition failed for {acquired.snapshot_id}: {acquired.error}\n"
            )
        snapshot = acquired.snapshot_id
        normalize(snapshot)
        extract_snapshot(snapshot)
    if snapshot:
        bundle = build(snapshot, "bm25")

        def loader():
            return f"local-{bundle.manifest['build_id']}", bundle, None

    else:

        def loader():
            return load(args.model_version)

    app = create_app(
        loader,
        workspace_dir=web / "dist-workspace",
        workspace_db=args.database,
        workspace_rasters=args.rasters,
        workspace_hsy_archives=args.hsy_archives,
        workspace_model=partial(
            Ollama,
            model=args.brief_model,
            url=args.ollama_url,
            expected_digest=args.brief_model_digest,
        ),
    )
    print(f"Open http://127.0.0.1:{args.port}/workspace/", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
