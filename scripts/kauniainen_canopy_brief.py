"""Draft a local evidence brief from the verified Kauniainen measurement archive."""

import argparse
from pathlib import Path

from eupolicyeo.generation import Ollama
from eupolicyeo.storage import file_hash, read_json, write_json
from eupolicyeo.workspace_brief import build_measured_canopy_brief


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_dir", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    measurement_path = args.case_dir / "measurement.json"
    measurement = read_json(measurement_path)
    receipt = read_json(args.case_dir / "qgis-verification.json")
    case = read_json(args.case_dir / "canopy-assessment.json")
    if file_hash(measurement_path) != receipt["measurement_sha256"]:
        parser.error("The archived measurement hash does not match the QGIS receipt.")
    # The read-only case edits the interpretation for readability and preserves the measured fields.
    if case != {**measurement, "limitations": case["limitations"], "qgis_verification": receipt}:
        parser.error("The case export differs from the checked measurement or QGIS receipt.")
    brief = build_measured_canopy_brief(case, Ollama)
    write_json(args.output, brief)
    print(f"Drafted {len(brief['claims'])} evidence claims with {brief['model']['name']}.")


if __name__ == "__main__":
    main()
