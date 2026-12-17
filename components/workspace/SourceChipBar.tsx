import Link from "next/link";
import { useState } from "react";
import { Database, Globe, SlidersHorizontal, X } from "lucide-react";
import type { Mode, MountedSource } from "./types";

interface SourceProps {
  sources: MountedSource[];
  mode: Mode;
  onRemove: (source: MountedSource) => void;
  onManage: () => void;
}

export function SourceChipBar({ sources, mode, onRemove, onManage }: SourceProps) {
  const [expanded, setExpanded] = useState(false);
  return (
    <section aria-label="Mounted sources" className="mb-2 text-xs text-secondary">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 py-1.5">
        <span className="mr-auto font-medium">Sources ({sources.length})</span>
        <Link href="/" className="hover:text-accent hover:underline">Knowledge sources</Link>
        <button onClick={onManage} className="flex items-center gap-1.5 font-medium text-accent hover:underline">
          <SlidersHorizontal size={13} /> Manage sources
        </button>
      </div>
      {sources.length ? (
        <div className="flex max-h-28 flex-wrap items-center gap-1.5 overflow-y-auto p-1">
          {(expanded ? sources : sources.slice(0, 4)).map((source) => {
            const rack = source.kind === "rack";
            const Icon = rack ? Globe : Database;
            const label = `${rack ? "Web rack" : "Document shard"}: ${source.name}`;
            return (
              <span key={`${source.kind}-${source.id}`} title={label}
                className={`inline-flex max-w-56 items-center gap-1.5 rounded-lg border py-1 pr-1 pl-2 ${rack ? "border-success/20 bg-success/5" : "border-accent/20 bg-accent-soft"}`}>
                <Icon size={13} className={rack ? "shrink-0 text-success" : "shrink-0 text-accent"} />
                <span className={`truncate ${source.name === source.id ? "font-mono" : ""}`}>{source.name}</span>
                <button aria-label={`Remove ${label}`} className="rounded p-1 hover:bg-surface" onClick={() => onRemove(source)}>
                  <X size={12} />
                </button>
              </span>
            );
          })}
          {sources.length > 4 && (
            <button aria-expanded={expanded} className="p-1 font-medium text-accent" onClick={() => setExpanded(!expanded)}>
              {expanded ? "Show less" : `+${sources.length - 4} more`}
            </button>
          )}
        </div>
      ) : (
        <p>{mode === "Scraping only" ? "Select a web rack to continue." : "Global GAS² auto-routing"}</p>
      )}
    </section>
  );
}
