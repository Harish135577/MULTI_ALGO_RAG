"""Run from the repository root with python -m backend.eval.run_eval."""

import argparse
import json
from pathlib import Path

from .datasets import load_jsonl_dataset
from .harness import run_evaluation


def format_markdown(report):
    columns = {
        "recall_at_5": "R@5", "recall_at_10": "R@10", "mrr": "MRR", "ndcg_at_10": "nDCG@10",
        "shard_recall": "Shard recall", "ari": "ARI", "shard_count": "Shards",
        "splits_triggered": "Splits", "shard_reduction_pct": "Shards skipped %",
        "chunk_reduction_pct": "Chunks skipped %", "latency_mean_ms": "Mean ms",
        "latency_p50_ms": "P50 ms", "latency_p95_ms": "P95 ms",
    }
    lines = [
        f"AMFS ({report['embedder']}) · {report['documents']} documents · "
        f"{report['chunks']} chunks · {report['queries']} queries",
        "",
        "| Configuration | " + " | ".join(columns.values()) + " |",
        "|---|" + "---:|" * len(columns),
    ]
    for name, result in report["results"].items():
        rows = result.items() if name.endswith("_ablation") else [(name, result)]
        for variant, values in rows:
            label = f"{name} / {variant}" if variant != name else name
            cells = [label]
            for key in columns:
                value = values[key]
                if value is None:
                    cells.append("N/A")
                elif isinstance(value, int):
                    cells.append(str(value))
                else:
                    cells.append(f"{value:.3f}")
            lines.append("| " + " | ".join(cells) + " |")
    lines.extend(["", "Lexical score uses " + report["lexical"] + ".",
                  "Ablations use GAS² with CSKG. Timings exclude embedding and indexing."])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embedder", choices=["deterministic", "real"], default="deterministic")
    parser.add_argument("--dataset", type=Path, help="Mixed JSONL file or BEIR directory")
    parser.add_argument("--output", type=Path, help="Write the JSON report to this file")
    args = parser.parse_args(argv)
    dataset = load_jsonl_dataset(args.dataset) if args.dataset else None
    report = run_evaluation(args.embedder, dataset)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(format_markdown(report))


if __name__ == "__main__":
    main()
