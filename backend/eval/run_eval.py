"""Run from the repository root with python -m backend.eval.run_eval."""

import argparse
import csv
import json
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

from .datasets import load_beir_dataset, load_jsonl_dataset, load_multi_beir_datasets, qrels_path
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
    "abstention_f1": "Abst. F1", "false_abstention_rate": "Answerable FPR",
}
SWEEP = {"recall": "R@K", "precision": "P@K", "mrr": "MRR@K", "ndcg": "nDCG@K"}


Rows = Iterable[tuple[str, dict]]
Table = tuple[str, dict[str, str], Rows]
SCALE = {
    "documents": "Docs", "queries": "Queries", "index_build_ms": "Build ms", "shard_count": "Shards",
    "splits_triggered": "Splits", "latency_mean_ms": "Mean ms", "latency_p95_ms": "P95 ms",
    "chunk_reduction_pct": "Chunks skipped %", "recall_at_10": "R@10",
}


def configurations(report: dict) -> Iterator[tuple[str, dict]]:
    for name, result in report["results"].items():
        if name.endswith("_ablation"):
            for variant, values in result.items():
                yield f"{name} / {variant}", values
        else:
            yield name, result


def display(value: int | float | None) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, int):
        return str(value)
    return f"{value:.3f}"


def scale_rows(report: dict) -> Iterator[tuple[str, dict]]:
    for point in report.get("scale_sweep", []):
        for name, values in point["results"].items():
            row = {}
            for key in SCALE:
                row[key] = point[key] if key in point else values[key]
            yield name, row


def comparison_tables(report: dict) -> Iterator[Table]:
    for caption, keys in (
        ("Retrieval quality", list(SUMMARY)[:6]),
        ("Index and search cost", list(SUMMARY)[6:10]),
        ("Retrieval latency", list(SUMMARY)[10:]),
    ):
        yield caption, {key: SUMMARY[key] for key in keys}, configurations(report)
    yield f"Abstention below cosine {report['abstain_below_cosine']}", DETECTION, configurations(report)
    for k in report["top_k_sweep"]:
        rows = [(name, values["top_k_sweep"][str(k)]) for name, values in configurations(report)]
        yield f"Answerable queries at K={k}", SWEEP, rows
    for name, points in report.get("abstention_sweep", {}).items():
        yield f"Abstention by cosine threshold for {name}", {"threshold": "Threshold"} | DETECTION, [
            (name, point) for point in points
        ]
    if report.get("scale_sweep"):
        yield "Corpus scaling with a shared index per size", SCALE, scale_rows(report)



def format_markdown(report: dict) -> str:
    lines = [
        f"## AMFS ({report['model']})", "",
        f"{report['documents']} documents · {report['chunks']} chunks · "
        f"{report['queries']} queries ({report['unanswerable_queries']} unanswerable)",
        "", f"Dataset SHA-256 `{report['dataset_sha256']}`",
    ]
    if "beir_splits" in report:
        splits = ", ".join(f"{name} ({split})" for name, split in report["beir_splits"].items())
        lines.extend(["", f"BEIR sample · {splits} · seed {report['seed']}"])
    for caption, columns, rows in comparison_tables(report):
        lines.extend(["", "### " + caption, "",
                      "| Configuration | " + " | ".join(columns.values()) + " |",
                      "|---|" + "---:|" * len(columns)])
        for name, values in rows:
            cells = [name] + [display(values[key]) for key in columns]
            lines.append("| " + " | ".join(cells) + " |")
    lines.extend(["", "Lexical score uses " + report["lexical"] + ".",
                  "Primary shard limit for M active shards is min(M, max(2, min(8, ceil(log2(max(2, M))) - 1))).",
                  "RRF weights are 1.0 for dense and 0.35 for lexical.",
                  f"RRF k={report['rrf_k']}, branch depth={report['branch_depth']}, MMR lambda={report['mmr_lambda']}.",
                  "Adaptive uses deduplication. Retrieval timings exclude embedding and indexing.",
                  "N/A indicates an undefined metric. Thresholds are descriptive only."])
    return "\n".join(lines)


def export_csv(report: dict, path: str | Path) -> None:
    fields = ["table", "configuration", "embedder", "dataset_sha256", "k"]
    fields.extend(f"{key}_at_k" for key in SWEEP)
    fields.extend(SUMMARY | DETECTION | SCALE)
    fields.append("threshold")
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        common = {"embedder": report["embedder"], "dataset_sha256": report["dataset_sha256"]}
        for name, values in configurations(report):
            row = {key: values[key] for key in SUMMARY | DETECTION}
            row.update(common, table="comparison", configuration=name)
            if not values["top_k_sweep"]:
                writer.writerow(row)
            for k, metrics in values["top_k_sweep"].items():
                row.update({f"{key}_at_k": metrics[key] for key in SWEEP})
                writer.writerow(dict(row, k=k))
        for name, points in report.get("abstention_sweep", {}).items():
            for point in points:
                row = {key: point[key] for key in DETECTION}
                writer.writerow(dict(common, **row, table="abstention", configuration=name, threshold=point["threshold"]))
        for name, row in scale_rows(report):
            writer.writerow(dict(common, **row, table="scale", configuration=name))



def latex_escape(text: str) -> str:
    return text.replace("_", r"\_").replace("%", r"\%")


def export_latex(report: dict, path: str | Path) -> None:
    lines = [f"% Dataset SHA-256 {report['dataset_sha256']}"]
    for caption, columns, rows in comparison_tables(report):
        lines.extend(latex_table(caption, columns, rows, report["model"]))
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def latex_table(caption: str, columns: dict[str, str], rows: Rows, embedder: str) -> list[str]:
    lines = [r"\begin{table*}[htbp]", r"\centering\footnotesize", r"\setlength{\tabcolsep}{3pt}",
             rf"\caption{{{latex_escape(caption)} ({embedder})}}", r"\begin{tabular}{l" + "r" * len(columns) + "}",
             r"\hline", "Configuration & " + " & ".join(map(latex_escape, columns.values())) + r" \\", r"\hline"]
    for name, values in rows:
        cells = [latex_escape(name)] + [display(values[key]) for key in columns]
        lines.append(" & ".join(cells) + r" \\")
    return lines + [r"\hline", r"\end{tabular}", r"\end{table*}", ""]


def parse_cutoffs(value: str) -> list[int]:
    try:
        cutoffs = [int(item) for item in value.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("Expected comma-separated positive integers") from None
    if min(cutoffs) < 1:
        raise argparse.ArgumentTypeError("Sizes and cutoffs must be positive")
    return cutoffs


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embedder", choices=["deterministic", "real"], default="deterministic")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--beir-dir", type=Path, action="append")
    parser.add_argument("--max-docs-per-domain", type=int, default=300)
    parser.add_argument("--max-queries-per-domain", type=int, default=50)
    parser.add_argument("--unanswerable-ratio", type=float, default=0.15)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--abstention-sweep", action="store_true")
    parser.add_argument("--scale-sweep", type=parse_cutoffs, default=())
    parser.add_argument("--export-md", type=Path)
    source.add_argument("--dataset", type=Path, help="Mixed JSONL file or BEIR directory")
    parser.add_argument("--output", type=Path, help="Write the JSON report to this file")
    parser.add_argument("--top-k-sweep", type=parse_cutoffs, default=(), metavar="3,5,10,20")
    parser.add_argument("--export-csv", type=Path)
    parser.add_argument("--export-latex", type=Path)
    args = parser.parse_args(argv)
    try:
        dataset = load_jsonl_dataset(args.dataset) if args.dataset else None
        if args.beir_dir:
            limits = args.max_docs_per_domain, args.max_queries_per_domain
            if len(args.beir_dir) == 1:
                dataset = load_beir_dataset(args.beir_dir[0], *limits, seed=args.seed)
            else:
                dataset = load_multi_beir_datasets(args.beir_dir, *limits, args.unanswerable_ratio, args.seed)
        report = run_evaluation(args.embedder, dataset, args.top_k_sweep,
                                abstention_sweep=args.abstention_sweep, scale_sweep=args.scale_sweep,
                                seed=args.seed)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    if args.beir_dir or args.scale_sweep:
        report["seed"] = args.seed
    if args.beir_dir:
        report["beir_splits"] = {path.resolve().name: qrels_path(path).stem for path in args.beir_dir}
    markdown = format_markdown(report)
    if args.export_md:
        args.export_md.write_text(markdown + "\n", encoding="utf-8")
    if args.output:
        if not (args.beir_dir or args.abstention_sweep or args.scale_sweep or args.export_md):
            # Preserve the Eval-2 JSON schema for existing CLI consumers.
            legacy = report["results"].copy()
            del legacy["adaptive_cskg_rrf"]
            legacy["adaptive_cskg_rrf_mmr"] = legacy["gas2_cskg_rrf_mmr"]
            report_json = dict(report, results=legacy)
        else:
            report_json = report
        args.output.write_text(json.dumps(report_json, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if args.export_csv:
        export_csv(report, args.export_csv)
    if args.export_latex:
        export_latex(report, args.export_latex)
    print(markdown)


if __name__ == "__main__":
    main()
