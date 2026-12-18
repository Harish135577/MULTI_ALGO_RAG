"use client";

import { useEffect, useRef, useState } from "react";
import { Workflow, X } from "lucide-react";
import { Badge, Button } from "@/components/ui";
import { StageInspector } from "./pipeline/StageInspector";
import { StageRail } from "./pipeline/StageRail";
import {
  customConfig, defaults, presetConfig, presetIds, presets, stages, type PipelineConfig, type StageId,
} from "./pipeline/stages";

interface CanvasProps {
  applied: PipelineConfig;
  onApply: (config: PipelineConfig) => void;
  onClose: () => void;
}

export default function PipelineCanvas({ applied, onApply, onClose }: CanvasProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState(applied);
  const [current, setCurrent] = useState<StageId>("query");
  const stage = stages.find((item) => item.id === current) ?? stages[0];
  const dirty = draft.preset !== applied.preset || draft.stage_mask !== applied.stage_mask;

  function toggleStage() {
    const mask = draft.stage_mask ^ stage.bit;
    setDraft(mask === applied.stage_mask ? applied : customConfig(mask));
  }

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    const previous = document.activeElement;
    element.showModal();
    return () => {
      element.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
    };
  }, []);

  return (
    <dialog ref={dialog} role="dialog" aria-modal="true" aria-labelledby="pipeline-title"
      aria-describedby="pipeline-status" onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
      className="m-auto w-[calc(100%-1rem)] max-w-5xl overflow-hidden rounded-2xl border border-border bg-surface-elevated text-foreground shadow-xl backdrop:bg-black/50 sm:w-[calc(100%-3rem)]">
      <div className="flex h-[min(720px,92dvh)] flex-col">
        <header className="shrink-0 border-b border-border px-3 py-2 sm:px-6 sm:py-4">
          <div className="flex items-center justify-between gap-1">
            <h2 id="pipeline-title" className="flex items-center gap-2 text-base font-semibold tracking-tight sm:text-xl">
              <Workflow className="hidden text-accent sm:block" size={21} />Pipeline configuration
            </h2>
            <Button variant="ghost" size="icon" aria-label="Close" onClick={onClose}><X size={18} /></Button>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2 sm:gap-4">
            <div role="group" aria-label="Preset" className="flex rounded-lg bg-surface-muted p-1">
              {presetIds.map((name) => (
                <button key={name} type="button" aria-pressed={name === draft.preset}
                  className="rounded-md px-1.5 py-2 text-xs font-medium text-secondary hover:text-foreground aria-pressed:bg-surface-elevated aria-pressed:text-accent aria-pressed:shadow-sm sm:px-4 sm:text-sm"
                  onClick={() => setDraft(presetConfig(name))}>
                  {presets[name].label}
                </button>
              ))}
            </div>
            <div aria-live="polite" className="flex flex-wrap items-center gap-2 text-xs text-secondary">
              <Badge variant={dirty ? "warning" : "accent"}>{dirty ? "Unsaved changes" : "Applied"}</Badge>
              Active · {applied.preset ? presets[applied.preset].label : "Custom"}
            </div>
          </div>
          <p id="pipeline-status" className="mt-2 text-xs text-secondary">
            {draft.preset === "agentic" ? "Routing and evidence checks with one synthesis pass. No agent loop." :
              !(draft.stage_mask & 4) ? "Retrieval is off. No sources will be fetched." :
              !(draft.stage_mask & 2) ? "Separate routing is off. Global retrieval can still route internally." :
              "Applied settings are used for new questions in this tab."}
          </p>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto lg:grid lg:grid-cols-[320px_minmax(0,1fr)]">
          <StageRail mask={draft.stage_mask} current={stage.id} onSelect={setCurrent} />
          <StageInspector stage={stage} enabled={Boolean(draft.stage_mask & stage.bit)} onToggle={toggleStage} />
        </div>
        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-3 py-3 sm:px-6">
          <Button variant="ghost" size="sm" onClick={() => setDraft(defaults)}>Restore defaults</Button>
          <div className="ml-auto flex gap-2">
            <Button variant="outline" size="sm" onClick={onClose}>Cancel</Button>
            <Button size="sm" className="min-w-20" onClick={() => onApply(draft)}>Apply</Button>
          </div>
        </footer>
      </div>
    </dialog>
  );
}
