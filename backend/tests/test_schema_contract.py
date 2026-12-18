"""Static PostgreSQL contract checks. No crawler imports or database needed."""

import ast
import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
FRESH = (BACKEND / "init_local_db.sql").read_text()
UPGRADE = (BACKEND / "migrations/001_amfs_schema_unification.sql").read_text()
ADDITIONS = {
    "knowledge_shards": '"resultant" vector(384)',
    "documents": '"docVector" vector(384)',
    "document_chunks": '"contentHash" TEXT',
    "scraping_racks": '"usedBytes" BIGINT NOT NULL DEFAULT 0',
}
LINKS = [
    ("documents", "shardId", "knowledge_shards"),
    ("document_chunks", "documentId", "documents"),
    ("document_chunks", "shardId", "knowledge_shards"),
    ("document_chunks", "rackId", "scraping_racks"),
    ("rack_centroids", "rackId", "scraping_racks"),
    ("shard_entities", "shardId", "knowledge_shards"),
    ("shard_edges", "sourceShardId", "knowledge_shards"),
    ("shard_edges", "targetShardId", "knowledge_shards"),
]


def tables(sql):
    return dict(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", sql, re.S))


@pytest.mark.parametrize("sql", [FRESH, UPGRADE], ids=["fresh", "upgrade"])
def test_schema(sql):
    bodies = tables(sql)
    assert {"telemetry_logs", "quarantine_queue"} <= bodies.keys()
    for table, declaration in ADDITIONS.items():
        assert declaration + "," in bodies[table]
    assert '"dataUsedMb" DOUBLE PRECISION' in bodies["scraping_racks"]
    assert "centroid vector(384) NOT NULL" in bodies["rack_centroids"]
    for table, column, parent in LINKS:
        assert re.search(
            rf'"{column}" TEXT(?: NOT NULL)? REFERENCES {parent}\(id\) ON DELETE CASCADE',
            bodies[table],
        )
    owner_check = (
        'CHECK ( ("documentId" IS NOT NULL AND "shardId" IS NOT NULL AND "rackId" IS NULL) '
        'OR ("documentId" IS NULL AND "shardId" IS NULL AND "rackId" IS NOT NULL) )'
    )
    assert owner_check in " ".join(bodies["document_chunks"].split())
    indexes = re.findall(r'CREATE (UNIQUE )?INDEX IF NOT EXISTS \w+ ON ([^;]+);', " ".join(sql.split()))
    for definition in (
        'documents ("shardId")', 'documents ("contentHash")',
        'document_chunks ("contentHash")', 'document_chunks ("documentId")',
        'document_chunks ("shardId")', 'document_chunks ("rackId")',
        'shard_edges ("sourceShardId", weight DESC)', 'rack_centroids ("rackId")',
        "document_chunks USING GIN (to_tsvector('english', content))",
    ):
        assert ("", definition) in indexes
    assert ("UNIQUE ", 'documents ("shardId", "contentHash") WHERE "contentHash" IS NOT NULL') in indexes


def test_upgrade_alters_existing_tables():
    for table, declaration in ADDITIONS.items():
        assert f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {declaration}" in " ".join(UPGRADE.split())
    for table, column, parent in LINKS[4:]:
        assert re.search(
            rf'ALTER TABLE {table} ADD CONSTRAINT "\w+" FOREIGN KEY \("{column}"\) '
            rf'REFERENCES {parent}\(id\) ON DELETE CASCADE NOT VALID', UPGRADE,
        )
    assert "ALTER TABLE document_chunks ADD CONSTRAINT document_chunks_owner CHECK" in UPGRADE


def test_crawler_sql_columns():
    bodies = tables(FRESH)
    tree = ast.parse((BACKEND / "crawler.py").read_text())
    seen = set()
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        if isinstance(call.func, ast.Attribute) and call.func.attr == "execute":
            query = call.args[0]
        elif isinstance(call.func, ast.Name) and call.func.id == "execute_values":
            query = call.args[1]
        else:
            continue
        sql = " ".join(ast.literal_eval(query).split())
        table, = re.findall(r'(?:FROM|INTO|UPDATE) (\w+)', sql)
        seen.add(table)
        columns = set(re.findall(r'^    ("\w+"|\w+) ', bodies[table], re.M))
        if sql.startswith("INSERT"):
            used = set(sql.split("(", 1)[1].split(")", 1)[0].split(", "))
        else:
            used = set(re.findall(r'"\w+"|\b[a-z_]\w*\b', sql)) - {table, "s"}
        if sql.startswith("SELECT * FROM scraping_racks"):
            used.update({'url', '"maxDataMb"', '"maxFileSizeMb"', '"usedBytes"'})
        assert used <= columns, (table, used - columns)
    assert seen == {"document_chunks", "scraping_racks", "rack_centroids", "telemetry_logs"}
