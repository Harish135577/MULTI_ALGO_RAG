import { BookOpen, GitCompare, Layers3, ListChecks } from "lucide-react";
import { Button } from "@/components/ui";
import type { Mode, MountedSource } from "./types";

interface EmptyProps {
  sources: MountedSource[];
  mode: Mode;
  onPrompt: (text: string) => void;
  onManage: () => void;
}

export function ChatEmptyState({ sources, mode, onPrompt, onManage }: EmptyProps) {
  const needsRack = mode === "Scraping only" && !sources.length;
  const names = sources.slice(0, 2).map((source) => source.name).join(" and ");
  const more = sources.length > 2 ? ` and ${sources.length - 2} more` : "";
  const scope = mode === "Global GAS²" ? "the indexed documents"
    : mode === "Web racks" || mode === "Scraping only" ? "the indexed web pages"
    : mode === "Document shards" ? "the selected documents" : "the selected sources";

  let subtitle = "Global GAS² auto-routing finds relevant shards for your question.";
  if (needsRack) subtitle = "Scraping only is selected. Mount a web rack to ask about its indexed pages.";
  else if (names) subtitle = `${mode} · ${names}${more}`;

  const prompts = [
    { icon: BookOpen, label: "Summarize", text: `Summarize the main topics in ${scope}.` },
    { icon: GitCompare, label: "Compare perspectives", text: `Compare the main viewpoints in ${scope}. Where do they differ?` },
    { icon: ListChecks, label: "Find key facts", text: `List the key facts in ${scope} and identify the supporting passages.` },
  ];

  return (
    <div className="flex min-h-full flex-col items-center justify-center px-5 py-10 text-center">
      <div className="mb-5 grid size-14 place-items-center rounded-2xl border border-accent/15 bg-accent-soft text-accent">
        <Layers3 size={29} strokeWidth={1.7} />
      </div>
      <h2 className="text-2xl font-semibold tracking-tight sm:text-3xl">How can I help you today?</h2>
      <p className="mt-3 max-w-lg text-sm leading-6 wrap-anywhere text-secondary">{subtitle}</p>
      <div className="mt-6 flex flex-wrap justify-center gap-2">
        {needsRack && <Button onClick={onManage}>Choose web racks</Button>}
        {prompts.map(({ icon: Icon, label, text }) => (
          <button key={label} onClick={() => onPrompt(text)}
            className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-4 py-2 text-sm text-secondary transition-colors hover:border-accent hover:text-accent">
            <Icon size={16} className="text-accent" />{label}
          </button>
        ))}
      </div>
    </div>
  );
}
