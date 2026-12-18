import json
import math

import pytest

from backend.eval import metrics
from backend.eval.datasets import load_builtin_corpus, load_jsonl_dataset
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
    for query in queries:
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
