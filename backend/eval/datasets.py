"""Authored, mixed JSONL and BEIR datasets. Labels and judgments are never embedded."""

import csv
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from random import Random


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    text: str
    domain: str = ""


@dataclass(frozen=True)
class Query:
    id: str
    text: str
    relevant_doc_ids: tuple[str, ...]
    primary_domain: str = ""

    @property
    def answerable(self) -> bool:
        return bool(self.relevant_doc_ids)


# Interleaved field reports exercise split handling under a common project name.
FIELD_REPORTS = [
    ("Marine Ecology", "Reef census", "",
     "Divers counted juvenile corals on fixed transects around the lagoon. Photographs established a baseline before the storm season."),
    ("Supply Chain Operations", "Port inventory", "",
     "The harbor team counted empty containers at the terminal. Damaged units were removed from the pool before dispatch."),
    ("Marine Ecology", "Water chemistry", "NPK",
     "A research vessel mapped salinity near the outer shelf. Duplicate bottles went to a shore laboratory for nutrient analysis."),
    ("Supply Chain Operations", "Container tracking", "EDI",
     "A failed barcode reader delayed unloading at the harbor. Dock workers recorded arrival times on paper and synchronized the scans later."),
    ("Marine Ecology", "Habitat mapping", "GPS",
     "Sonar surveys revealed seagrass beds beyond the protected lagoon. Researchers marked each meadow boundary on the new charts."),
    ("Supply Chain Operations", "Loading schedule", "ETA",
     "The terminal moved crane inspections to the night shift. Ships arriving at dawn could unload freight without waiting for equipment."),
]

APPENDICES = {
    "0-3": """
The checkout service sends a payment request to the current leader. A client timeout
does not establish whether the operation failed. During the exercise the first
leader appended the request and replicated it to a majority before the network
dropped the response. The client then repeated the same purchase through another
gateway. Both gateways had previously kept their own caches of recent requests.
Those caches disagreed after the connection moved, so the recovery team looked
for a durable record of the original result.

The revised protocol records the merchant identifier, request identifier and
response together with the balance change. A client must retain its identifier
across retries. Reuse with a different amount produces a conflict rather than
a second transfer. Operators retain completed records for the full retry window
and review late arrivals before deleting any record. The replay test deliberately
lost the first acknowledgement and verified that the recovered response matched
the original receipt. The ledger contained a single debit.

A final fault injection moved the client to another region during leader election.
The new leader read the committed receipt from the replicated log and returned it
without submitting another payment to the downstream processor.""",
    "4-6": """
At each monitoring station the deck crew sealed three replicate bottles and
scanned their labels into the voyage manifest. A fourth bottle contained clean
water and travelled with the samples as a field blank. The crew placed a calibrated
probe between the inner bags and recorded its serial number. A second recorder
tracked ambient conditions outside the insulated box. The two devices had
different clocks, so the laboratory aligned the traces against the departure
scan before estimating exposure.

When the ferry missed its scheduled connection, the courier transferred two
boxes to a backup vehicle. The transfer sheet listed the original seal numbers
and the time the replacement vehicle departed. Staff compared the internal probe
trace with the outer recorder and found that only the outer sensor showed a
temperature excursion. They retained both files with the manifest and flagged
one missing scan for review. The field blank travelled through the same handoff
and was processed alongside the replicate bottles.

The laboratory report distinguishes an interruption in the courier tracking
feed from an excursion recorded inside the sealed container. Reviewers used
the internal trace to decide which seawater samples could proceed to sequencing.""",
}


CASES = {
    "Distributed Systems": ("Raft Replication", [
        "A partition isolated the leader. Without a quorum of replicas it could not commit new log entries.",
        "Leader election stalled when election timers expired together. Randomized timeouts reduced split votes.",
        "A follower restored a snapshot before replaying the remaining log entries. Compaction bounded disk usage.",
        "The client retried a timed out payment. An idempotency key prevented duplicate writes after failover.",
        "Read replicas served stale balances. A quorum read barrier checked leadership before returning a balance.",
        "Batching log writes reduced disk flush latency but raised the tail latency of individual requests.",
        "Joint consensus required both old and new majorities during a replica membership change.",
        "The recovery drill compared committed log offsets before promoting a replacement leader after failover.",
    ]),
    "Cardiology": ("Cardiac Telemetry", [
        "A wearable ECG recorded irregular RR intervals. A clinician annotated atrial fibrillation on the rhythm strip.",
        "Motion artifacts mimicked atrial fibrillation. The ECG reviewer compared the rhythm strip with accelerometer traces.",
        "Echocardiography showed reduced left ventricular ejection fraction in the heart failure registry.",
        "The heart failure audit linked rising pulmonary pressure with changes in ventricular filling on echocardiography.",
        "The pacemaker log showed loss of capture. Lead impedance rose abruptly during the monitoring interval.",
        "A Holter recording captured premature ventricular beats. The report quantified ectopic burden over twenty four hours.",
        "Serial troponin values and ST elevation were recorded in the acute coronary syndrome cohort.",
        "Exercise testing recorded heart rate recovery and oxygen uptake during supervised cardiac rehabilitation.",
    ]),
    "Corporate Tax Law": ("Corporate Tax", [
        "The transfer pricing file compares royalties charged to subsidiaries with unrelated licensing agreements.",
        "An intercompany loan review used comparable borrowing rates to document the transfer pricing adjustment.",
        "The deferred tax schedule reconciles temporary differences between book depreciation and asset tax basis.",
        "Loss carryforwards created a deferred tax asset. Forecast taxable income supported the recoverability review.",
        "The customs ledger tied import duties to shipment invoices and recorded the declared value of each consignment.",
        "Withholding on cross border dividends was reconciled against residency certificates and treaty claims.",
        "Research credit workpapers linked engineering payroll to qualifying experiments and excluded routine maintenance.",
        "The permanent establishment review traced local contract approvals to overseas sales offices.",
    ]),
    "Quantum Optimization": ("Quantum Circuits", [
        "The QAOA circuit encodes a MaxCut graph. Alternating cost and mixer layers approximate the maximum cut.",
        "Noisy QAOA simulations showed that deeper mixer layers reduced MaxCut approximation quality on sparse graphs.",
        "The Ising Hamiltonian encodes a vehicle routing problem. Penalty terms discourage infeasible delivery routes.",
        "A QUBO formulation represents warehouse capacity as a quadratic penalty on binary allocation variables.",
        "Readout error mitigation inverted a calibration matrix to estimate corrected bitstring probabilities.",
        "The variational eigensolver estimates ground state energy by measuring Pauli operators on trial states.",
        "Parameter shift gradients required two shifted circuit evaluations for each rotation angle.",
        "Increasing shot counts reduced sampling variance but increased execution time on the quantum processor.",
    ]),
    "Marine Ecology": ("Coral Reef", [
        "A marine heatwave raised sea surface temperature. Bleaching surveys recorded widespread loss of symbiotic algae.",
        "Divers compared bleaching recovery after heat stress in shaded and exposed coral colonies.",
        "Acidification lowered carbonate saturation. Calcification slowed in juvenile reef builders.",
        "A plankton bloom followed nutrient runoff from the estuary. Chlorophyll readings peaked near the river mouth.",
        "Underwater microphones recorded reef fish calls at dusk. Acoustic diversity varied with habitat complexity.",
        "Larval settlement traps measured recruitment downstream of the spawning area during spring tides.",
        "Cold chain temperature sensors tracked seawater samples during transport to the marine genetics laboratory.",
        "Environmental DNA sequencing detected invasive fish in seawater samples before visual surveys confirmed arrival.",
    ]),
    "Supply Chain Operations": ("Freight Logistics", [
        "The cold chain audit checked temperature sensors on refrigerated shipments. Transit delays caused excursions.",
        "Cold chain operators calibrated temperature sensors against reference probes before loading refrigerated containers.",
        "Vehicle routing minimized delivery distance subject to driver shifts and customer time windows.",
        "Warehouse capacity constrained pallet allocation. A slotting model kept fast moving stock near dispatch.",
        "The customs broker matched import duties to shipment invoices before releasing the consignment.",
        "Safety stock covered uncertain supplier lead times. The reorder point increased with demand variance.",
        "A port strike delayed inbound containers. Diversion to another terminal reduced expected demurrage.",
        "Supplier scorecards tracked late deliveries and rejected units against purchase order quantities.",
    ]),
}

BRIDGES = [
    ("monitor", "Distributed Systems", "Raft Replication for Cardiac Telemetry",
     "A hospital ECG gateway uses a quorum of replicas to preserve rhythm strips during failover. "
     "An idempotency key prevents duplicate alerts for atrial fibrillation when a client retries."),
    ("solver", "Quantum Optimization", "Quantum Circuits for Freight Logistics",
     "The dispatch team compared a QUBO warehouse capacity model with an Ising vehicle routing model. "
     "Freight Logistics supplied delivery time windows and binary pallet allocation constraints."),
    ("samples", "Marine Ecology", "Coral Reef sampling with Freight Logistics",
     "A cold chain failure warmed seawater samples before environmental DNA sequencing. "
     "The marine team matched temperature sensors to refrigerated shipment logs to exclude damaged samples."),
    ("duties", "Corporate Tax Law", "Corporate Tax review of Freight Logistics",
     "The customs broker reconciled import duties and shipment invoices with the corporate tax ledger. "
     "The tax team traced each consignment to the declared value on the original invoice."),
]

JUDGMENTS = [
    ("What happens to quorum writes and reads during a leader partition?", "0-0 0-4"),
    ("Which recovery operation follows log compaction?", "0-2"),
    ("How can ECG reviewers distinguish atrial fibrillation from motion artifacts?", "1-0 1-1"),
    ("Which echocardiography measurements appear in heart failure audits?", "1-2 1-3"),
    ("Which unrelated comparables support transfer pricing for loans and royalties?", "2-0 2-1"),
    ("What creates deferred tax assets and temporary differences?", "2-2 2-3"),
    ("How do mixer layers affect QAOA MaxCut approximation quality?", "3-0 3-1"),
    ("Which circuit evaluations estimate parameter shift gradients?", "3-6"),
    ("Which coral bleaching surveys measure heat stress and recovery?", "4-0 4-1"),
    ("What explains the estuary chlorophyll peak?", "4-3"),
    ("How are refrigerated shipment temperature sensors checked?", "5-0 5-1"),
    ("How does demand variance affect safety stock?", "5-5"),
    ("How can failover retries avoid duplicate ECG alerts for atrial fibrillation?", "0-3 1-0 monitor"),
    ("How are vehicle routing and warehouse capacity encoded for dispatch optimization?", "3-2 3-3 5-2 5-3 solver"),
    ("Which cold chain records identify damaged seawater samples in transit?", "4-6 5-0 samples"),
    ("How are customs duties reconciled with shipment invoices across tax and freight teams?", "2-4 5-4 duties"),
]


def load_builtin_corpus():
    documents = []
    for number, (domain, title, tag, note) in enumerate(FIELD_REPORTS):
        text = f"# {title}\nDelta Bay: {tag}\n{note}"
        documents.append(Document(f"bay-{number}", title, text, domain))
    domains = list(CASES)
    for index, domain in enumerate(domains):
        heading, notes = CASES[domain]
        for number, note in enumerate(notes):
            title = f"{heading} — {' '.join(note.split()[:5])}"
            key = f"{index}-{number}"
            text = f"# {heading}\n{note}" + APPENDICES.get(key, "")
            documents.append(Document(key, title, text, domain))
    for doc_id, domain, title, note in BRIDGES:
        documents.append(Document(doc_id, title, f"# {title}\n{note}", domain))
    domain_by_id = {doc.id: doc.domain for doc in documents}
    queries = []
    for i, (question, ids) in enumerate(JUDGMENTS):
        relevant = tuple(ids.split())
        queries.append(Query(f"q{i}", question, relevant, domain_by_id[relevant[0]]))
    queries.append(Query("bay", "How were seagrass and coral habitats mapped in Delta Bay?",
                         ("bay-0", "bay-4"), "Marine Ecology"))
    queries.extend([
        Query("ood-astronomy", "Which exoplanets orbit the star TRAPPIST-1?", (), "Astronomy"),
        Query("ood-music", "Who composed the opera The Magic Flute?", (), "Music"),
        Query("ood-geology", "When did Mount Vesuvius last erupt?", (), "Geology"),
        Query("unknown-ship", "What was the registration number of the Delta Bay research vessel?", (), "Marine Ecology"),
        Query("unknown-ecg", "Which manufacturer supplied the wearable ECG gateway?", (), "Cardiology"),
    ])
    return documents, queries


Dataset = tuple[list[Document], list[Query]]


def _records(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def load_jsonl_dataset(path: str | Path) -> Dataset:
    """Read mixed document/query rows or a BEIR directory."""
    path = Path(path)
    if path.is_dir():
        return load_beir_dataset(path)
    records = _records(path)

    documents, queries = [], []
    for row in records:
        key = row.get("id", row.get("_id"))
        text = row.get("text") or row.get("query") or row.get("title", "")
        if key is None or not str(key).strip() or not text.replace("\x00", "").strip():
            raise ValueError("Each record needs an id and nonempty text")
        key = str(key)
        if row.get("type") == "query" or "query" in row or "relevant_doc_ids" in row:
            ids = row.get("relevant_doc_ids")
            if not isinstance(ids, list):
                raise ValueError(f"Missing judgments for {key}")
            if row.get("answerable", bool(ids)) is not bool(ids):
                raise ValueError(f"Inconsistent answerability for {key}")
            queries.append(Query(key, text, tuple(map(str, ids)), row.get("primary_domain", "")))
        else:
            domain = row.get("domain") or row.get("metadata", {}).get("domain", "")
            documents.append(Document(key, row.get("title") or "untitled", text, domain))

    known = {doc.id for doc in documents}
    if not documents or not queries or len(known) != len(documents):
        raise ValueError("Expected unique documents and labeled queries")
    if len({query.id for query in queries}) != len(queries):
        raise ValueError("Duplicate query id")
    for query in queries:
        if not known.issuperset(query.relevant_doc_ids):
            raise ValueError(f"Unknown relevant document for {query.id}")
    return documents, queries


def qrels_path(directory: Path) -> Path:
    for split in ("test", "dev"):
        path = directory / "qrels" / f"{split}.tsv"
        if path.is_file():
            return path
    raise ValueError(f"Missing qrels/test.tsv or qrels/dev.tsv in {directory}")


def _beir_row(row: dict) -> tuple[str, str]:
    if not isinstance(row, dict) or row.get("_id") is None or not str(row["_id"]).strip():
        raise ValueError("BEIR records require an _id")
    key = str(row["_id"]).strip()
    text = (row.get("text") or "").replace("\x00", "").strip()
    if not text:
        text = (row.get("title") or "").replace("\x00", "").strip()
    return key, text


def _beir_queries(directory: Path, domain: str) -> list[Query]:
    # Remove blank passages before judgments count toward sampling limits.
    blank_docs = {key for key, text in map(_beir_row, _records(directory / "corpus.jsonl")) if not text}
    judgments: dict[str, dict[str, None]] = {}
    with qrels_path(directory).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if not {"query-id", "corpus-id", "score"}.issubset(reader.fieldnames or []):
            raise ValueError("Expected BEIR query-id, corpus-id and score columns")
        for row in reader:
            if row["corpus-id"] not in blank_docs and float(row["score"]) > 0:
                judgments.setdefault(row["query-id"], {})[row["corpus-id"]] = None
    queries = []
    seen = set()
    for row in _records(directory / "queries.jsonl"):
        key, text = _beir_row(row)
        if key in seen:
            raise ValueError(f"Duplicate query id {key}")
        seen.add(key)
        if text and key in judgments:
            queries.append(Query(key, text, tuple(judgments[key]), domain))
    if not queries or judgments.keys() - seen:
        raise ValueError(f"Missing positively judged queries in {directory}")
    return queries


def _sample_beir(
    directory: Path, domain: str, candidates: list[Query], excluded: set[str],
    max_docs: int | None, max_queries: int | None, rng: Random,
) -> Dataset:
    if any(limit is not None and limit < 1 for limit in (max_docs, max_queries)):
        raise ValueError("Document and query limits must be positive")
    required: set[str] = set()
    queries = []
    for query in candidates:
        gold = set(query.relevant_doc_ids)
        if gold & excluded or (max_docs is not None and len(required | gold) > max_docs):
            continue
        required.update(gold)
        queries.append(query)
        if len(queries) == max_queries:
            break
    if not queries:
        raise ValueError(f"No complete judgments fit in {directory}. Increase max_docs.")

    # Reservoir sampling bounds passage storage even for a large source collection.
    capacity = None if max_docs is None else max_docs - len(required)
    seen = set()
    documents = []
    extras: list[Document] = []
    eligible = 0
    for row in _records(directory / "corpus.jsonl"):
        key, text = _beir_row(row)
        if key in seen:
            raise ValueError(f"Duplicate corpus id {key}")
        seen.add(key)
        if not text or key in excluded:
            continue
        doc = Document(key, row.get("title") or "untitled", text, domain)
        if capacity is None or key in required:
            documents.append(doc)
        else:
            eligible += 1
            if len(extras) < capacity:
                extras.append(doc)
            elif capacity:
                index = rng.randrange(eligible)
                if index < capacity:
                    extras[index] = doc
    if not (required | excluded) <= seen:
        raise ValueError(f"Unknown relevant document in {directory}")
    documents.extend(extras)
    if max_docs is not None:
        rng.shuffle(documents)
    return documents, queries


def load_beir_dataset(
    beir_dir: str | Path, max_docs: int | None = None, max_queries: int | None = None,
    domain_label: str | None = None, seed: int = 42,
) -> Dataset:
    directory = Path(beir_dir)
    domain = domain_label or directory.resolve().name
    candidates = _beir_queries(directory, domain)
    rng = Random(seed)
    if max_docs is not None or max_queries is not None:
        rng.shuffle(candidates)
    return _sample_beir(directory, domain, candidates, set(), max_docs, max_queries, rng)


def load_multi_beir_datasets(
    beir_dirs: Sequence[str | Path], max_docs_per_domain: int = 300,
    max_queries_per_domain: int = 50, unanswerable_ratio: float = 0.15, seed: int = 42,
) -> Dataset:
    """Mix independently judged collections and add explicitly identified two-part questions."""
    directories = [Path(path).resolve() for path in beir_dirs]
    if any(":" in path.name for path in directories):
        raise ValueError("Domain names cannot contain the ID separator (:)")
    if not 2 <= len(directories) <= 4 or len({path.name for path in directories}) != len(directories):
        raise ValueError("Choose two to four BEIR directories with distinct names")
    if not 0 <= unanswerable_ratio < 1 or min(max_docs_per_domain, max_queries_per_domain) < 1:
        raise ValueError("Expected positive limits and an unanswerable ratio in [0, 1)")
    rng = Random(seed)
    documents: list[Document] = []
    queries: list[Query] = []
    domains: list[list[Query]] = []
    for directory in directories:
        domain = directory.name
        candidates = _beir_queries(directory, domain)
        rng.shuffle(candidates)
        anchor = next((q for q in candidates if len(q.relevant_doc_ids) <= max_docs_per_domain), None)
        if anchor is None:
            raise ValueError(f"No complete judgments fit in {domain}. Increase max_docs_per_domain.")
        limit = min(max_queries_per_domain, len(candidates))
        target = min(limit - 1, max(1, round(limit * unanswerable_ratio))) if unanswerable_ratio else 0
        held_out = []
        excluded: set[str] = set()
        for candidate in candidates:
            if len(held_out) == target:
                break
            if set(anchor.relevant_doc_ids).isdisjoint(candidate.relevant_doc_ids):
                excluded.update(candidate.relevant_doc_ids)
                held_out.append(candidate)

        docs, positives = _sample_beir(
            directory, domain, candidates, excluded, max_docs_per_domain, limit - len(held_out), rng,
        )
        prefix = f"{domain}:"
        for doc in docs:
            documents.append(replace(doc, id=prefix + doc.id))
        labeled = []
        for query in positives:
            ids = tuple(prefix + key for key in query.relevant_doc_ids)
            labeled.append(replace(query, id=prefix + query.id, relevant_doc_ids=ids))
        domains.append(labeled)
        queries.extend(labeled)
        for query in held_out:
            queries.append(replace(query, id=prefix + query.id, relevant_doc_ids=()))

    for i, left in enumerate(domains):
        for j in range(i + 1, len(domains)):
            first, second = rng.choice(left), rng.choice(domains[j])
            queries.append(Query(
                f"cross-{i}-{j}", f"1. {first.text}\n2. {second.text}",
                first.relevant_doc_ids + second.relevant_doc_ids, first.primary_domain,
            ))
    rng.shuffle(documents)
    rng.shuffle(queries)
    return documents, queries
