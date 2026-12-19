import csv
import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from backend.eval import metrics
from backend.eval.datasets import load_builtin_corpus, load_jsonl_dataset
from backend.eval.harness import diversify, fuse_chunks
from backend.eval.run_eval import main


def test_rank_metrics():
    ranked = ["x", "a", "y", "b"]
    relevant = {"a", "b", "c"}
    assert metrics.recall_at_k(ranked, relevant, 3) == 1 / 3
    assert metrics.mrr(ranked, relevant) == 0.5
    gain = 1 / math.log2(3) + 1 / math.log2(5)
    ideal = 1 + 1 / math.log2(3) + 0.5
    assert metrics.ndcg_at_k(ranked, relevant, 4) == pytest.approx(gain / ideal)
    assert metrics.ndcg_at_k(["a", "a"], ["a"], 2) == 1
    assert metrics.recall_at_k(ranked, [], 5) == 0
    assert metrics.mrr([], relevant) == 0
    assert metrics.ndcg_at_k(ranked, relevant, 0) == 0


def test_chance_corrected_clustering():
    truth = [0, 0, 1, 1]
    assert metrics.adjusted_rand_index(truth, ["b", "b", "a", "a"]) == 1
    assert metrics.adjusted_rand_index(truth, [1] * 4) == 0
    assert metrics.adjusted_rand_index([0] * 4, [1] * 4) == 1
    assert metrics.adjusted_rand_index(truth, [0, 1, 0, 1]) == -0.5
    with pytest.raises(ValueError):
        metrics.adjusted_rand_index(truth, [0, 1])


def test_reduction_and_percentiles():
    reductions = metrics.reduction_percentages({"small": 1, "large": 99}, ["large"])
    assert reductions == dict(shard_reduction_pct=50, chunk_reduction_pct=1)
    assert metrics.latency_percentiles([1, 3, 5]) == pytest.approx(dict(mean=3, p50=3, p95=4.8))


def test_ground_truth_includes_cross_domain_judgments():
    docs, queries = load_builtin_corpus()
    domains = {doc.id: doc.domain for doc in docs}
    assert len(set(domains.values())) >= 6
    cross_domain = 0
    assert [q.id for q in queries if q.answerable] == [f"q{i}" for i in range(16)] + ["bay"]
    assert sum(not q.answerable for q in queries) == 5
    for query in queries:
        if not query.answerable:
            assert query.relevant_doc_ids == ()
            continue
        labels = {domains[key] for key in query.relevant_doc_ids}
        assert query.primary_domain in labels
        cross_domain += len(labels) > 1
    assert cross_domain >= 4


def test_custom_jsonl_cli(tmp_path):
    path = tmp_path / "custom.jsonl"
    path.write_text('{"_id":"d","text":"replica election"}\n'
                    '{"id":"q","query":"election","relevant_doc_ids":["d"]}\n')
    output = tmp_path / "results.json"
    main(["--dataset", str(path), "--output", str(output)])
    result = json.loads(output.read_text())["results"]["gas2_plus_cskg"]
    assert result["recall_at_5"] == 1
    assert result["ari"] is None
    path.write_text(path.read_text().replace('["d"]', '["missing"]'))
    with pytest.raises(ValueError, match="Unknown relevant"):
        load_jsonl_dataset(path)


def test_beir_positive_judgments(tmp_path):
    (tmp_path / "corpus.jsonl").write_text('{"_id":"d","text":"quorum"}\n')
    (tmp_path / "queries.jsonl").write_text('{"_id":"q","text":"votes"}\n')
    (tmp_path / "qrels").mkdir()
    (tmp_path / "qrels/test.tsv").write_text(
        "query-id\tcorpus-id\tscore\nq\td\t2\nq\tother\t0\n"
    )
    docs, queries = load_jsonl_dataset(tmp_path)
    assert queries[0].relevant_doc_ids == (docs[0].id,)


def test_cli_reproducibility(tmp_path, capsys):
    reports = []
    for i in range(2):
        path = tmp_path / f"report-{i}.json"
        main(["--embedder", "deterministic", "--output", str(path)])
        assert "| Configuration |" in capsys.readouterr().out
        report = json.loads(path.read_text())
        assert report["chunks"] > report["documents"]
        results = report["results"]
        assert set(results) == {
            "exhaustive_dense", "exhaustive_hybrid", "gas2_centroid_only", "gas2_plus_cskg",
            "fingerprint_ablation", "threshold_ablation",
            "gas2_cskg_rrf", "gas2_cskg_rrf_mmr", "naive_dense", "adaptive_cskg_rrf_mmr",
        }
        assert results["gas2_plus_cskg"]["splits_triggered"] >= 1
        assert results["exhaustive_dense"]["chunk_reduction_pct"] == 0
        assert results["exhaustive_hybrid"]["shard_recall"] == 1
        assert set(results["fingerprint_ablation"]) == {"sf", "chunk_mean"}
        assert set(results["threshold_ablation"]) == {"adaptive", "fixed_0.42", "fixed_0.60"}
        assert results["threshold_ablation"]["adaptive"] == results["gas2_plus_cskg"]
        assert results["fingerprint_ablation"]["sf"] == results["gas2_plus_cskg"]
        for name, row in results.items():
            variants = row.values() if name.endswith("_ablation") else [row]
            for values in variants:
                for metric in ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10", "shard_recall"):
                    assert 0 <= values[metric] <= 1
                assert -1 <= values["ari"] <= 1
                assert values["shard_count"] >= 1
                assert 0 <= values["chunk_reduction_pct"] <= 100
                assert 0 <= values["shard_reduction_pct"] <= 100
                assert 0 <= values.pop("latency_p50_ms") <= values.pop("latency_p95_ms")
                assert values.pop("latency_mean_ms") >= 0
        reports.append(report)
    assert reports[0] == reports[1]


def test_rrf_combines_independent_chunk_ranks():
    corpus = SimpleNamespace(owners=["first", "both", "third"], texts=["a", "b", "c"])
    dense = {0: 0.99, 1: 0.7, 2: 0.1}
    scores = fuse_chunks(corpus, dense, {0: 0.0, 1: 0.8, 2: 0.6}, depth=2)
    assert list(scores) == [1, 0, 2]
    assert scores[1] == pytest.approx(1 / 62 + 0.35 / 61)
    assert scores[2] == pytest.approx(0.35 / 62)
    assert fuse_chunks(corpus, dense, {0: 0, 1: 0}, 1) == {0: 1 / 61}


def test_mmr_defers_redundant_document():
    vectors = np.array([[1, 0], [1, 0], [0, 1]])
    assert diversify([0, 1, 2], vectors, {0: 1, 1: 0.98, 2: 0.9}) == [0, 2, 1]


def test_cutoff_metrics_and_abstention():
    sweep = metrics.top_k_metrics([(["x", "a"], ["a"])], [1, 3])
    assert sweep["1"] == dict(recall=0, precision=0, mrr=0, ndcg=0)
    assert sweep["3"] == pytest.approx(dict(recall=1, precision=1 / 3, mrr=0.5, ndcg=1 / math.log2(3)))
    rates = metrics.abstention_metrics([0.1, 0.2], [0, 0.1, 0.5], 0.2)
    assert rates["abstention_precision"] == rates["abstention_recall"] == 2 / 3
    assert rates["false_abstention_rate"] == 0.5
    assert metrics.abstention_metrics([1.0], [], 0.2)["abstention_recall"] is None


def test_sweep_exports_match_measured_values(tmp_path, capsys):
    report_path = tmp_path / "report.json"
    csv_path = tmp_path / "results.csv"
    tex_path = tmp_path / "results.tex"
    main(["--top-k-sweep", "3,5,10,20", "--output", str(report_path),
          "--export-csv", str(csv_path), "--export-latex", str(tex_path)])
    assert "K=20" in capsys.readouterr().out
    report = json.loads(report_path.read_text())
    results = report["results"]
    assert results["naive_dense"] == results["exhaustive_dense"]
    assert results["adaptive_cskg_rrf_mmr"] == results["gas2_cskg_rrf_mmr"]
    assert results["exhaustive_dense"]["shard_recall"] == 1.0
    sweep = results["gas2_cskg_rrf"]["top_k_sweep"]
    assert list(sweep) == ["3", "5", "10", "20"]
    assert sweep["5"]["recall"] == results["gas2_cskg_rrf"]["recall_at_5"]
    with csv_path.open(newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if r["configuration"] == "gas2_cskg_rrf"]
    assert [row["k"] for row in rows] == list(sweep)
    for row in rows:
        for key, value in sweep[row["k"]].items():
            assert float(row[f"{key}_at_k"]) == value
    tex = tex_path.read_text()
    assert tex.count(r"\begin{tabular}") == tex.count(r"\end{tabular}") == 8
    assert r"Chunks skipped \%" in tex
    assert fr"gas2\_cskg\_rrf & {sweep['3']['recall']:.3f} & {sweep['3']['precision']:.3f}" in tex


def test_only_unanswerable_queries(tmp_path):
    path = tmp_path / "negative.jsonl"
    path.write_text('{"id":"doc","text":"payment retries"}\n'
                    '{"id":"neg","text":"nebula","relevant_doc_ids":[],"answerable":false}\n')
    output = tmp_path / "report.json"
    main(["--dataset", str(path), "--output", str(output), "--top-k-sweep", "5"])
    report = json.loads(output.read_text())
    assert report["unanswerable_queries"] == 1
    assert report["results"]["gas2_cskg_rrf"]["recall_at_5"] is None


@pytest.mark.parametrize("value", ["0", "5,-1", "3,,5", "x"])
def test_invalid_cutoffs(value):
    with pytest.raises(SystemExit) as error:
        main(["--top-k-sweep", value])
    assert error.value.code == 2
