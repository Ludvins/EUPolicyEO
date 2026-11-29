"""Prepare pinned offline translation models for the local analyst workspace."""

import argparse
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import httpx

from eupolicyeo.local_translation import MODEL_FILES, PACKAGES
from eupolicyeo.settings import artifacts
from eupolicyeo.storage import file_hash, read_json, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, help="Install previously downloaded archives")
    args = parser.parse_args()
    root = artifacts() / "translation"
    root.mkdir(parents=True, exist_ok=True)
    for language, (name, prefix, expected) in PACKAGES.items():
        target = root / language
        if target.exists():
            manifest = read_json(target / "manifest.json")
            if (
                manifest["archive_sha256"] != expected
                or set(manifest["files"]) - MODEL_FILES
                or any(file_hash(target / part) != sha for part, sha in manifest["files"].items())
            ):
                raise ValueError(f"Existing {language} model failed integrity check")
            print(f"{language}: already installed")
            continue
        with TemporaryDirectory(dir=root) as temporary:
            stage = Path(temporary)
            filename = name + ".argosmodel"
            archive = args.archive_dir / filename if args.archive_dir else stage / filename
            if not args.archive_dir:
                with (
                    httpx.stream(
                        "GET",
                        f"https://argos-net.com/v1/{filename}",
                        follow_redirects=True,
                        timeout=60,
                    ) as response,
                    archive.open("wb") as stream,
                ):
                    response.raise_for_status()
                    for chunk in response.iter_bytes():
                        stream.write(chunk)
                        if stream.tell() > 200_000_000:
                            raise ValueError("Translation archive exceeds its size limit")
            if file_hash(archive) != expected:
                raise ValueError(f"Unexpected SHA-256 for {filename}")
            folder = stage / language
            files = {}
            with ZipFile(archive) as package:
                for part in sorted(MODEL_FILES):
                    member = f"{prefix}/{part}"
                    if member not in package.namelist():
                        continue
                    destination = folder / part
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with package.open(member) as source, destination.open("wb") as stream:
                        copyfileobj(source, stream)
                    files[part] = file_hash(destination)
            write_json(folder / "manifest.json", {"archive_sha256": expected, "files": files})
            folder.rename(target)
            print(f"{language}: installed {name}")


if __name__ == "__main__":
    main()
