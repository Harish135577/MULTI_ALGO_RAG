import csv
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from backend.eval import fetch_beir
from backend.eval.datasets import load_beir_dataset, load_multi_beir_datasets
from backend.eval.harness import run_evaluation
from backend.eval.metrics import abstention_sweep
from backend.eval.run_eval import main


def collection(path: Path, split: str = "test") -> Path:
    (path / "qrels").mkdir(parents=True)
    for filename, count in (("corpus", 12), ("queries", 5)):
        with (path / f"{filename}.jsonl").open("w", encoding="utf-8") as stream:
            for i in range(count):
                topic = i // 2 if filename == "corpus" else i
                record = {"_id": str(i), "text": f"{path.name} topic {topic} research findings"}
                stream.write(json.dumps(record) + "\n")
    with (path / f"qrels/{split}.tsv").open("w", encoding="utf-8") as stream:
        stream.write("query-id\tcorpus-id\tscore\n")
        for i in range(5):
            stream.write(f"{i}\t{2 * i}\t1\n{i}\t{2 * i + 1}\t2\n{i}\t11\t0\n")
    return path


@pytest.mark.parametrize("split", ["test", "dev"])
def test_sample_keeps_complete_judgments(tmp_path: Path, split: str) -> None:
    path = collection(tmp_path / "biology", split)
    docs, queries = load_beir_dataset(path, 5, 4, "life", 9)
    assert (docs, queries) == load_beir_dataset(path, 5, 4, "life", 9)
    assert len(docs) == 5 and len(queries) == 2
    assert {doc.domain for doc in docs} == {"life"}
    for query in queries:
        i = int(query.id)
        assert query.relevant_doc_ids == (str(2 * i), str(2 * i + 1))
        assert set(query.relevant_doc_ids) <= {doc.id for doc in docs}
    with pytest.raises(ValueError, match="complete judgments"):
        load_beir_dataset(path, max_docs=1)


def test_skips_blank_beir_records_and_their_judgments(tmp_path: Path) -> None:
    path = collection(tmp_path / "finance")
    for filename in ("corpus.jsonl", "queries.jsonl"):
        with (path / filename).open("a", encoding="utf-8") as stream:
            stream.write('{"_id": "blank", "title": "", "text": "   "}\n')
    with (path / "qrels/test.tsv").open("a", encoding="utf-8") as stream:
        stream.write("0\tblank\t1\nblank\t0\t1\n")

    docs, queries = load_beir_dataset(path)
    assert [doc.id for doc in docs] == [str(i) for i in range(12)]
    assert [query.id for query in queries] == [str(i) for i in range(5)]
    assert queries[0].relevant_doc_ids == ("0", "1")


def test_domain_and_holdout_isolation(tmp_path: Path) -> None:
    paths = [collection(tmp_path / name) for name in ("science", "finance")]
    docs, queries = load_multi_beir_datasets(paths)
    assert (docs, queries) == load_multi_beir_datasets(paths)
    assert {doc.domain for doc in docs} == {"science", "finance"}
    ids = {doc.id for doc in docs}
    assert len(ids) == len(docs)
    assert len({q.id for q in queries}) == len(queries)
    assert sum(not q.answerable for q in queries) == 2
    assert any(len({key.split(":")[0] for key in q.relevant_doc_ids}) == 2 for q in queries)
    for query in queries:
        if query.answerable:
            assert set(query.relevant_doc_ids) <= ids
        else:
            domain, key = query.id.split(":")
            assert ids.isdisjoint({f"{domain}:{2 * int(key)}", f"{domain}:{2 * int(key)+1}"})


def test_thresholds_are_strict() -> None:
    low, high = abstention_sweep([0.2, 0.6], [0.1, 0.3, 0.4], [0.2, 0.4])
    assert low["abstention_precision"] == 1
    assert low["abstention_recall"] == 1 / 3
    assert low["abstention_f1"] == 0.5
    assert low["answerable_fpr"] == 0
    assert high["abstention_precision"] == high["abstention_recall"] == high["abstention_f1"] == 2 / 3
    assert high["answerable_fpr"] == 0.5


def test_adaptive_removes_duplicate_passages(tmp_path: Path) -> None:
    data = load_beir_dataset(collection(tmp_path / "science"), 2, 1)
    results = run_evaluation(dataset=data)["results"]
    assert results["adaptive_cskg_rrf"]["recall_at_10"] == 0.5
    assert results["gas2_cskg_rrf_mmr"]["recall_at_10"] == 1


def test_scale_and_publication_tables(tmp_path: Path) -> None:
    left, right = collection(tmp_path / "biology"), collection(tmp_path / "finance", "dev")
    report, md, csv_path, tex = [tmp_path / f"paper.{ext}" for ext in ("json", "md", "csv", "tex")]
    main(["--beir-dir", str(left), "--beir-dir", str(right), "--abstention-sweep",
          "--scale-sweep", "8,4,8,100", "--output", str(report), "--export-md", str(md),
          "--export-csv", str(csv_path), "--export-latex", str(tex)])
    data = json.loads(report.read_text())
    assert data["beir_splits"] == {"biology": "test", "finance": "dev"}
    points = data["scale_sweep"]
    assert [p["documents"] for p in points] == [4, 8, data["documents"]]
    assert len({p["queries"] for p in points}) == 1
    markdown, latex = md.read_text(), tex.read_text()
    assert latex.count(r"\begin{tabular}") == latex.count(r"\end{tabular}") > 4
    with csv_path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    scale = [row for row in rows if row["table"] == "scale"]
    assert len(scale) == 4 * len(points)
    for point in points:
        assert point["index_build_ms"] >= 0 and point["shard_count"] >= 1
        for mode, result in point["results"].items():
            assert 0 <= result["chunk_reduction_pct"] <= 100
            assert 0 <= result["recall_at_10"] <= 1
            assert min(result["latency_mean_ms"], result["latency_p95_ms"]) >= 0
            row = next(r for r in scale if r["configuration"] == mode and int(r["documents"]) == point["documents"])
            assert float(row["latency_p95_ms"]) == result["latency_p95_ms"]
            cells = [mode, row["documents"], row["queries"], f"{point['index_build_ms']:.3f}"]
            assert "| " + " | ".join(cells) + " |" in markdown
            assert " & ".join(cells).replace("_", r"\_") + " & " in latex
    for row in rows:
        if row["table"] == "abstention":
            measured = data["abstention_sweep"][row["configuration"]]
            match = next(p for p in measured if p["threshold"] == float(row["threshold"]))
            assert float(row["abstention_f1"]) == match["abstention_f1"]


def test_manual_fetch_extracts_only_evaluation_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = collection(tmp_path / "science")
    archive = tmp_path / "science.zip"
    with ZipFile(archive, "w") as bundle:
        for path in ("queries.jsonl", "corpus.jsonl", "qrels/test.tsv"):
            bundle.write(source / path, f"science/{path}")
        bundle.writestr("science/extra.txt", "unused")
    monkeypatch.setattr(fetch_beir, "urlopen", lambda url, timeout: archive.open("rb"))
    cached = fetch_beir.fetch("science", tmp_path / "cache")
    assert load_beir_dataset(cached) == load_beir_dataset(source)
    assert not (cached / "extra.txt").exists()
