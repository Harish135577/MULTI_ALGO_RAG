import { LockKeyhole } from "lucide-react";
import { Badge } from "@/components/ui";
import { enabled, stages, type Preset, type Selections, type Stage } from "./stages";

interface RailProps {
  preset: Preset;
  selections: Selections;
  current: Stage;
  onSelect: (stage: Stage) => void;
}

export function StageRail({ preset, selections, current, onSelect }: RailProps) {
  return (
    <nav aria-label="Pipeline stages" className="border-b border-border bg-background p-3 lg:overflow-y-auto lg:border-r lg:border-b-0">
      <ol className="relative grid grid-cols-5 gap-1 lg:grid-cols-1 lg:gap-2 lg:before:absolute lg:before:inset-y-10 lg:before:left-[26px] lg:before:w-px lg:before:bg-border-strong">
        {stages.map((stage) => {
          const active = enabled(stage, preset);
          const items = selections[stage.id];
          const summary = items.length ? items.join(", ") : "No algorithms selected";
          return (
            <li className="relative min-w-0" key={stage.id}>
              <button type="button" disabled={!active} aria-current={stage === current ? "step" : undefined}
                aria-label={`Stage ${stage.id}: ${stage.name}, ${active ? items.length + " selected" : "disabled"}`}
                onClick={() => onSelect(stage)}
                className="group flex w-full items-center justify-center gap-1 rounded-lg border border-transparent py-2 text-left enabled:hover:bg-surface-muted disabled:text-muted aria-current:border-accent/50 aria-current:bg-accent-soft lg:gap-2 lg:p-3">
                <span className="grid size-5 shrink-0 place-items-center rounded-full bg-surface font-mono text-xs ring-1 ring-border-strong group-aria-current:bg-accent group-aria-current:text-white group-aria-current:ring-accent lg:size-7 dark:group-aria-current:text-background">
                  {stage.id}
                </span>
                <span className="hidden min-w-0 flex-1 lg:block">
                  <span className="block text-sm font-medium">{stage.name}</span>
                  <span className="mt-1 block truncate text-xs text-secondary" title={active ? summary : undefined}>
                    {active ? summary : `Off in ${preset}`}
                  </span>
                </span>
                {active ? (
                  <Badge className="hidden lg:inline-flex" variant={items.length ? "accent" : "neutral"}>{items.length}</Badge>
                ) : <LockKeyhole size={13} />}
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
