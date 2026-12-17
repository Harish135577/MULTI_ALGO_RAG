"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronRight, Workflow, X } from "lucide-react";
import { Badge, Button } from "@/components/ui";
import { StageInspector } from "./pipeline/StageInspector";
import { StageRail } from "./pipeline/StageRail";
import { defaults, enabled, modified, presets, stages, type Preset, type Stage } from "./pipeline/stages";

export default function PipelineCanvas({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [preset, setPreset] = useState<Preset>("Modular");
  const [selections, setSelections] = useState(defaults);
  const [stage, setStage] = useState<Stage>(stages[0]);
  const manual = stages.some((item) => enabled(item, preset) && modified(item, selections[item.id]));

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

  function restore() {
    setPreset("Modular");
    setSelections(defaults);
    setStage(stages[0]);
  }

  return (
    <dialog ref={dialog} role="dialog" aria-modal="true" aria-labelledby="pipeline-title"
      aria-describedby="pipeline-preview" onCancel={(event) => {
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
              {presets.map((name) => (
                <button key={name} type="button" aria-pressed={name === preset}
                  className="rounded-md px-1.5 py-2 text-xs font-medium text-secondary hover:text-foreground aria-pressed:bg-surface-elevated aria-pressed:text-accent aria-pressed:shadow-sm sm:px-4 sm:text-sm"
                  onClick={() => {
                    setPreset(name);
                    if (!enabled(stage, name)) setStage(stages[2]);
                  }}>
                  {name}
                </button>
              ))}
            </div>
            <div aria-live="polite" className="flex flex-wrap items-center gap-2">
              <Badge variant={manual ? "warning" : "accent"}>{manual ? "Manual override active" : "Preset active"}</Badge>
              {manual && <span className="text-xs text-secondary">Selections differ from {preset} defaults.</span>}
            </div>
          </div>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto lg:grid lg:grid-cols-[320px_minmax(0,1fr)] lg:grid-rows-1 lg:overflow-hidden">
          <StageRail preset={preset} selections={selections} current={stage} onSelect={setStage} />
          <StageInspector key={stage.id} stage={stage} preset={preset} selection={selections[stage.id]}
            onChange={(items) => setSelections({ ...selections, [stage.id]: items })} />
        </div>
        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-border px-3 py-3 sm:px-6 sm:py-4">
          <div className="space-y-1.5 text-xs text-secondary">
            <div className="flex items-center gap-1">
              <span className="mr-1">Selected per stage</span>
              {stages.map((item, index) => (
                <span key={item.id} className="flex items-center gap-1" title={item.name}>
                  {index > 0 && <ChevronRight size={12} aria-hidden="true" />}
                  <span className="sr-only">{item.name}: </span>
                  <strong className="text-foreground">{enabled(item, preset) ? selections[item.id].length : "Off"}</strong>
                </span>
              ))}
            </div>
            <p id="pipeline-preview">Preview only. Changes reset on close and don’t affect chat.</p>
          </div>
          <div className="ml-auto flex gap-2">
            <Button variant="ghost" size="sm" onClick={restore}>Restore defaults</Button>
            <Button size="sm" className="min-w-20" onClick={onClose}>Done</Button>
          </div>
        </footer>
      </div>
    </dialog>
  );
}
