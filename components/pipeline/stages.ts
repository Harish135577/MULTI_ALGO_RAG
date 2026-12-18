export const stages = [
  {
    id: "query", bit: 1, name: "Query Transformation",
    purpose: "Pass the original question through unchanged. Rewriting is planned.",
    algorithms: [
      { id: "hyde", label: "HyDE", status: "planned" },
      { id: "multi_query", label: "Multi-Query Rewriting", status: "planned" },
      { id: "step_back", label: "Step-Back Prompting", status: "planned" },
    ],
  },
  {
    id: "routing", bit: 2, name: "Intent & Metadata Routing",
    purpose: "Plan global search using shard centroids and graph neighbors. Mounted sources take precedence.",
    algorithms: [
      { id: "gas2_shard_router", label: "GAS² shard router", status: "live" },
      { id: "cskg_expansion", label: "CSKG one-hop expansion", status: "live" },
      { id: "metadata_router", label: "Metadata Hard-Gate", status: "planned" },
      { id: "intent_classifier", label: "Intent classifier", status: "planned" },
    ],
  },
  {
    id: "retrieval", bit: 4, name: "Core Retrieval Engine",
    purpose: "Search for passages with dense and lexical retrieval, combined by reciprocal rank fusion.",
    algorithms: [
      { id: "gas2_retrieval", label: "GAS² hybrid retrieval", status: "live" },
      { id: "dense_vector", label: "Dense vector only", status: "planned" },
      { id: "lexical_fts", label: "Lexical full-text search only", status: "planned" },
      { id: "bm25", label: "BM25", status: "planned" },
    ],
  },
  {
    id: "reranking", bit: 8, name: "Post-Retrieval Optimization",
    purpose: "Check selected evidence IDs and retain a passage if the selection loses all available evidence.",
    algorithms: [
      { id: "deduplication", label: "Deduplication", status: "planned" },
      { id: "mmr", label: "Maximal marginal relevance", status: "planned" },
      { id: "cross_encoder", label: "Cross-encoder", status: "planned" },
      { id: "cohere_rerank", label: "Cohere Rerank", status: "planned" },
    ],
  },
  {
    id: "synthesis", bit: 16, name: "Evaluation & Synthesis",
    purpose: "Generate an answer from retrieved evidence. Turn this stage off to return sources only.",
    algorithms: [
      { id: "offline_llm_synthesis", label: "Standard generation · Local Ollama", status: "live" },
      { id: "citation_grounding", label: "Citation grounding", status: "planned" },
      { id: "self_critique", label: "Self-critique", status: "planned" },
      { id: "crag", label: "Corrective RAG", status: "planned" },
      { id: "self_rag", label: "Self-RAG loop", status: "planned" },
    ],
  },
] as const;

export type Stage = typeof stages[number];
export type StageId = Stage["id"];
type Algorithm = Stage["algorithms"][number];
type LiveId = Extract<Algorithm, { status: "live" }>["id"];
type Selections = Partial<Record<StageId, readonly LiveId[]>>;

const routing = ["gas2_shard_router", "cskg_expansion"] as const;
const retrieval = ["gas2_retrieval"] as const;
const synthesis = ["offline_llm_synthesis"] as const;

export const presets = {
  naive: { label: "Naïve", stageMask: 20, selectedAlgorithms: { retrieval, synthesis } },
  adaptive: { label: "Adaptive", stageMask: 22, selectedAlgorithms: { routing, retrieval, synthesis } },
  modular: { label: "Modular", stageMask: 31, selectedAlgorithms: { routing, retrieval, synthesis } },
  agentic: { label: "Agentic", stageMask: 30, selectedAlgorithms: { routing, retrieval, synthesis } },
} as const satisfies Record<string, { label: string; stageMask: number; selectedAlgorithms: Selections }>;

export type Preset = keyof typeof presets;
export const presetIds = Object.keys(presets) as Preset[];

export interface PipelineConfig {
  version: 1;
  preset: Preset | null;
  stage_mask: number;
  selected_algorithms: Selections;
}

export function presetConfig(preset: Preset): PipelineConfig {
  const { stageMask, selectedAlgorithms } = presets[preset];
  return { version: 1, preset, stage_mask: stageMask, selected_algorithms: selectedAlgorithms };
}

export function customConfig(mask: number): PipelineConfig {
  const selected: Selections = {};
  for (const stage of stages) {
    if (!(mask & stage.bit)) continue;
    const ids: LiveId[] = [];
    for (const algorithm of stage.algorithms) {
      if (algorithm.status === "live") ids.push(algorithm.id);
    }
    if (ids.length) selected[stage.id] = ids;
  }
  return { version: 1, preset: null, stage_mask: mask, selected_algorithms: selected };
}

export const defaults = presetConfig("modular");
export const storageKey = "workspace.pipeline.v1";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function loadPipelineConfig(): PipelineConfig {
  try {
    const saved: unknown = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
    if (!isRecord(saved) || saved.version !== 1) return defaults;
    const { preset, stage_mask: mask, selected_algorithms: selections } = saved;
    if (typeof mask !== "number" || !Number.isInteger(mask) || mask < 0 || mask > 31) return defaults;
    const id = presetIds.find((key) => key === preset);
    if (preset !== null && !id) return defaults;
    const config = id ? presetConfig(id) : customConfig(mask);
    if (mask !== config.stage_mask || !isRecord(selections)) return defaults;
    const expected = Object.entries(config.selected_algorithms);
    if (Object.keys(selections).length !== expected.length) return defaults;
    for (const [stage, ids] of expected) {
      const stored = selections[stage];
      if (!Array.isArray(stored) || stored.length !== ids.length || !ids.every((key) => stored.includes(key))) {
        return defaults;
      }
    }
    return config;
  } catch {
    return defaults;
  }
}
