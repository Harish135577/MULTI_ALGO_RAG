"""Run from the repository root with python -m backend.eval.run_eval."""

import argparse
import csv
import json
from pathlib import Path

from .datasets import load_jsonl_dataset
from .harness import run_evaluation


SUMMARY = {
    "recall_at_5": "R@5", "recall_at_10": "R@10", "mrr": "MRR", "ndcg_at_10": "nDCG@10",
    "shard_recall": "Shard recall", "ari": "ARI", "shard_count": "Shards",
    "splits_triggered": "Splits", "shard_reduction_pct": "Shards skipped %",
    "chunk_reduction_pct": "Chunks skipped %", "latency_mean_ms": "Mean ms",
    "latency_p50_ms": "P50 ms", "latency_p95_ms": "P95 ms",
}
DETECTION = {
    "true_abstentions": "TP", "false_abstentions": "FP",
    "abstention_precision": "Abst. P", "abstention_recall": "Abst. R",
    "false_abstention_rate": "FPR",
}
SWEEP = {"recall": "R@K", "precision": "P@K", "mrr": "MRR@K", "ndcg": "nDCG@K"}


def configurations(report):
    for name, result in report["results"].items():
        if name.endswith("_ablation"):
            for variant, values in result.items():
                yield f"{name} / {variant}", values
        else:
            yield name, result


def display(value):
    if value is None:
        return "N/A"
    if isinstance(value, int):
        return str(value)
    return f"{value:.3f}"


def format_markdown(report):
    columns = SUMMARY | DETECTION
    lines = [
        f"AMFS ({report['embedder']}) · {report['documents']} documents · "
        f"{report['chunks']} chunks · {report['queries']} queries ({report['unanswerable_queries']} unanswerable)",
        "",
        "| Configuration | " + " | ".join(columns.values()) + " |",
        "|---|" + "---:|" * len(columns),
    ]
    for name, values in configurations(report):
        lines.append("| " + " | ".join([name] + [display(values[key]) for key in columns]) + " |")

    cutoffs = report["top_k_sweep"]
    if cutoffs:
        lines.extend(["", "Answerable queries · Recall@K / Precision@K / MRR@K / nDCG@K", "",
                      "| Configuration | " + " | ".join(f"K={k}" for k in cutoffs) + " |",
                      "|---|" + "---:|" * len(cutoffs)])
        for name, values in configurations(report):
            cells = [name]
            for k in cutoffs:
                row = values["top_k_sweep"][str(k)]
                cells.append(" / ".join(display(row[key]) for key in SWEEP))
            lines.append("| " + " | ".join(cells) + " |")
    lines.extend(["", "Lexical score uses " + report["lexical"] + ".",
                  f"RRF k={report['rrf_k']}, branch depth={report['branch_depth']}, MMR lambda={report['mmr_lambda']}.",
                  f"Abstain when the first result's cosine is below {report['abstain_below_cosine']}.",
                  "Ablations use GAS² with CSKG. Timings exclude embedding and indexing."])
    return "\n".join(lines)


def export_csv(report, path):
    columns = SUMMARY | DETECTION
    fields = ["configuration", "embedder", "dataset_sha256", "k"]
    fields.extend(f"{key}_at_k" for key in SWEEP)
    fields.extend(columns)
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for name, values in configurations(report):
            row = {key: values[key] for key in columns}
            row.update(configuration=name, embedder=report["embedder"], dataset_sha256=report["dataset_sha256"])
            if not values["top_k_sweep"]:
                writer.writerow(row)
            for k, metrics in values["top_k_sweep"].items():
                row.update({f"{key}_at_k": metrics[key] for key in SWEEP})
                writer.writerow(dict(row, k=k))


def latex_escape(text):
    return text.replace("_", r"\_").replace("%", r"\%")


def export_latex(report, path):
    tables = [
        ("Retrieval quality", list(SUMMARY)[:6]),
        ("Index and search cost", list(SUMMARY)[6:10]),
        ("Retrieval latency", list(SUMMARY)[10:]),
        (f"Abstention below cosine {report['abstain_below_cosine']}", list(DETECTION)),
    ]
    lines = [f"% Dataset SHA-256 {report['dataset_sha256']}"]
    for caption, keys in tables:
        columns = {key: (SUMMARY | DETECTION)[key] for key in keys}
        rows = configurations(report)
        lines.extend(latex_table(caption, columns, rows, report["embedder"]))
    for k in report["top_k_sweep"]:
        rows = ((name, values["top_k_sweep"][str(k)]) for name, values in configurations(report))
        lines.extend(latex_table(f"Answerable queries at K={k}", SWEEP, rows, report["embedder"]))
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def latex_table(caption, columns, rows, embedder):
    lines = [r"\begin{table*}[htbp]", r"\centering\footnotesize", r"\setlength{\tabcolsep}{3pt}",
             rf"\caption{{{caption} ({embedder})}}", r"\begin{tabular}{l" + "r" * len(columns) + "}",
             r"\hline", "Configuration & " + " & ".join(map(latex_escape, columns.values())) + r" \\", r"\hline"]
    for name, values in rows:
        cells = [latex_escape(name)] + [display(values[key]) for key in columns]
        lines.append(" & ".join(cells) + r" \\")
    return lines + [r"\hline", r"\end{tabular}", r"\end{table*}", ""]


def parse_cutoffs(value):
    try:
        cutoffs = [int(item) for item in value.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("Expected comma-separated positive integers") from None
    if min(cutoffs) < 1:
        raise argparse.ArgumentTypeError("Top-K cutoffs must be positive")
    return cutoffs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embedder", choices=["deterministic", "real"], default="deterministic")
    parser.add_argument("--dataset", type=Path, help="Mixed JSONL file or BEIR directory")
    parser.add_argument("--output", type=Path, help="Write the JSON report to this file")
    parser.add_argument("--top-k-sweep", type=parse_cutoffs, default=(), metavar="3,5,10,20")
    parser.add_argument("--export-csv", type=Path)
    parser.add_argument("--export-latex", type=Path)
    args = parser.parse_args(argv)
    dataset = load_jsonl_dataset(args.dataset) if args.dataset else None
    report = run_evaluation(args.embedder, dataset, args.top_k_sweep)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if args.export_csv:
        export_csv(report, args.export_csv)
    if args.export_latex:
        export_latex(report, args.export_latex)
    print(format_markdown(report))


if __name__ == "__main__":
    main()
