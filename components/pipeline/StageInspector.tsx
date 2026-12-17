import { LockKeyhole, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui";
import { locked, stageDefaults, type Preset, type Stage } from "./stages";

interface InspectorProps {
  stage: Stage;
  preset: Preset;
  selection: readonly string[];
  onChange: (selection: readonly string[]) => void;
}

export function StageInspector({ stage, preset, selection, onChange }: InspectorProps) {
  const baseline = stageDefaults(stage, preset, selection);
  const unchanged = baseline.length === selection.length && baseline.every((name) => selection.includes(name));

  return (
    <section aria-labelledby="stage-title" className="min-w-0 p-4 lg:overflow-y-auto lg:p-6">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold text-accent">Stage {stage.id} of 5</span>
        <Button size="sm" variant="ghost" disabled={unchanged} onClick={() => onChange(baseline)}>
          <RotateCcw size={14} /> Reset stage
        </Button>
      </div>
      <h3 id="stage-title" className="mt-1 text-lg font-semibold tracking-tight">{stage.name}</h3>
      <p className="mt-1 text-sm text-secondary">{stage.purpose}</p>
      <fieldset className="mt-5 min-w-0 space-y-2">
        <legend className="mb-2 text-xs font-medium text-secondary">Algorithms · Select any combination</legend>
        {stage.algorithms.map(([name, description]) => {
          const checked = selection.includes(name);
          const disabled = locked(preset, name);
          return (
            <label key={name} className="flex cursor-pointer items-start gap-3 rounded-xl border border-border bg-surface p-3 hover:border-border-strong has-checked:border-accent has-checked:bg-accent-soft has-disabled:cursor-not-allowed has-disabled:border-border has-disabled:bg-surface-muted sm:p-4">
              <input type="checkbox" checked={checked} disabled={disabled} aria-label={name}
                className="mt-0.5 size-4 shrink-0 accent-accent"
                onChange={() => onChange(checked ? selection.filter((item) => item !== name) : [...selection, name])} />
              <span className="text-sm">
                <span className="font-semibold">{name}</span>
                <span className="mt-0.5 block text-secondary">{description}</span>
                {disabled && (
                  <span className="mt-2 flex items-center gap-1 text-xs text-secondary">
                    <LockKeyhole size={12} /> Locked by Agentic preset
                  </span>
                )}
              </span>
            </label>
          );
        })}
      </fieldset>
    </section>
  );
}
