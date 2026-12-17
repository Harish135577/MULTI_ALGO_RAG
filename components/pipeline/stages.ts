export const presets = ["Naïve", "Agentic", "Adaptive", "Modular"] as const;
export type Preset = typeof presets[number];

export const stages = [
  {
    id: 1,
    name: "Query Transformation",
    purpose: "Reframe the question before searching for evidence.",
    algorithms: [
      ["HyDE", "Draft a hypothetical answer to guide similarity search."],
      ["Multi-Query Rewriting", "Search with several phrasings of the same question."],
      ["Step-Back Prompting", "Broaden the question to find relevant background concepts."],
    ],
  },
  {
    id: 2,
    name: "Intent & Metadata Routing",
    purpose: "Choose where to search based on the request.",
    algorithms: [
      ["Metadata Hard-Gate", "Restrict the search to sources matching metadata filters."],
      ["Semantic Router", "Route the query by its meaning and intent."],
    ],
  },
  {
    id: 3,
    name: "Core Retrieval Engine",
    purpose: "Find candidate passages across the chosen sources.",
    algorithms: [
      ["Offline k-NN", "Find nearest neighbors in a local index."],
      ["Dense Vector", "Match passages by embedding similarity."],
      ["BM25", "Rank documents by query terms and their frequency."],
      ["GraphRAG", "Follow relationships between entities to gather context."],
    ],
  },
  {
    id: 4,
    name: "Post-Retrieval Optimization",
    purpose: "Refine the order of evidence before generation.",
    algorithms: [
      ["Cohere Rerank", "Reorder passages by their relevance to the question."],
      ["Reciprocal Rank Fusion (RRF)", "Combine result lists using each passage’s rank."],
    ],
  },
  {
    id: 5,
    name: "Evaluation & Synthesis",
    purpose: "Compose and evaluate an answer using retrieved evidence.",
    algorithms: [
      ["Standard Generation", "Generate a response directly from the available context."],
      ["CRAG (Corrective)", "Assess retrieval quality and seek corrections for weak evidence."],
      ["Self-RAG Loop", "Reflect on the draft and retrieve more context as needed."],
    ],
  },
] as const;

export type Stage = typeof stages[number];
export type Selections = Record<Stage["id"], readonly string[]>;

// Presets change editability while sharing the same initial selections.
export const defaults: Selections = {
  1: [],
  2: ["Metadata Hard-Gate"],
  3: ["Offline k-NN"],
  4: [],
  5: ["Standard Generation"],
};

export function enabled(stage: Stage, preset: Preset) {
  return preset === "Adaptive" || preset === "Modular" || stage.id === 3 || stage.id === 5;
}

export function locked(preset: Preset, algorithm: string) {
  return preset === "Agentic" && algorithm === "Standard Generation";
}

export function stageDefaults(stage: Stage, preset: Preset, current: readonly string[]) {
  const names: string[] = [];
  for (const [name] of stage.algorithms) {
    const source = locked(preset, name) ? current : defaults[stage.id];
    if (source.includes(name)) names.push(name);
  }
  return names;
}

export function modified(stage: Stage, current: readonly string[]) {
  const initial = defaults[stage.id];
  return initial.length !== current.length || initial.some((name) => !current.includes(name));
}
