"""Manually cache BEIR evaluation files from the UKP release archives."""

import argparse
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

CACHE = Path(__file__).resolve().parent / ".cache" / "beir"
RELEASE = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets"


def fetch(name: str, cache: Path = CACHE) -> Path:
    if not name.isascii() or not name.replace("-", "").isalnum():
        raise ValueError("Expected a BEIR dataset name")
    target = cache / name
    if target.is_dir():
        return target
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache) as work:
        archive = Path(work) / "release.zip"
        with urlopen(f"{RELEASE}/{name}.zip", timeout=90) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
        staging = Path(work) / "dataset"
        (staging / "qrels").mkdir(parents=True)
        with ZipFile(archive) as source:
            files = ["corpus.jsonl", "queries.jsonl"]
            for split in ("test", "dev"):
                if f"{name}/qrels/{split}.tsv" in source.namelist():
                    files.append(f"qrels/{split}.tsv")
            if len(files) == 2:
                raise ValueError(f"No test or dev judgments for {name}")
            for path in files:
                with source.open(f"{name}/{path}") as data, (staging / path).open("wb") as output:
                    shutil.copyfileobj(data, output)
        staging.rename(target)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("datasets", nargs="+")
    parser.add_argument("--cache", type=Path, default=CACHE)
    args = parser.parse_args()
    for name in args.datasets:
        print(fetch(name, args.cache))


if __name__ == "__main__":
    main()
