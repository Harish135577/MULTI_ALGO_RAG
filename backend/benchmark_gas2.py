import time
import httpx

API_BASE = "http://127.0.0.1:8000"

TEST_QUERIES = [
    "What are Harish's core technical skills and cloud projects?",
    "List the students in the 2023 CSE AI batch.",
    "What is the SM-RAG research paper about?",
]


def run_benchmark():
    print("=" * 72)
    print("GAS²-RAG OFFLINE PERFORMANCE BENCHMARK (MacBook Air M4)")
    print("=" * 72)

    with httpx.Client(timeout=120.0) as client:
        # 1. Health & CSKG Overview
        health = client.get(f"{API_BASE}/api/health").json()
        cskg = client.get(f"{API_BASE}/api/cskg").json()
        print(f"Database Status : {health.get('database', 'unknown')}")
        print(f"Total Shards    : {cskg.get('node_count', 0)}")
        print(f"CSKG Graph Edges: {cskg.get('edge_count', 0)}")
        print("-" * 72)

        latencies = []
        reductions = []

        # 2. Run Unmounted 3-Stage GAS²-RAG Queries
        for idx, query in enumerate(TEST_QUERIES, start=1):
            t0 = time.perf_counter()
            resp = client.post(
                f"{API_BASE}/api/chat/query",
                json={
                    "query": query,
                    "rack_ids": [],
                    "shard_ids": [],
                    "model": "llama3-8b",
                    "online": False,
                    "top_k": 5,
                },
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            resp.raise_for_status()
            data = resp.json()

            trace = data.get("gas2_trace", {})
            reduction = float(trace.get("search_space_reduction_pct", 0.0))
            latencies.append(elapsed_ms)
            reductions.append(reduction)

            s1_titles = [s["title"] for s in trace.get("stage1_routed_shards", [])]
            s2_titles = [n["title"] for n in trace.get("stage2_graph_neighbors", [])]

            print(f"[Query {idx}] {query}")
            print(f"  Mode            : {trace.get('mode')}")
            print(f"  Total Latency   : {elapsed_ms:.1f} ms (Retrieval + Local Llama 3.1)")
            print(f"  Stage 1 Shards  : {', '.join(s1_titles) if s1_titles else 'None'}")
            print(f"  Stage 2 (1-Hop) : {', '.join(s2_titles) if s2_titles else 'None'}")
            print(f"  Shards Searched : {trace.get('shards_searched')}/{trace.get('total_shards')}")
            print(f"  Space Skipped   : {reduction:.1f}%")
            print(f"  Chunks Used     : {data.get('chunks_used', 0)}")
            print("-" * 72)

        avg_latency = sum(latencies) / len(latencies)
        avg_reduction = sum(reductions) / len(reductions)
        print(f"AVERAGE END-TO-END LATENCY : {avg_latency:.1f} ms")
        print(f"AVERAGE SEARCH SPACE SAVED : {avg_reduction:.1f}%")
        print("=" * 72)


if __name__ == "__main__":
    run_benchmark()