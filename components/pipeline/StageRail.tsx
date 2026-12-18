import { stages, type StageId } from "./stages";

interface RailProps {
  mask: number;
  current: StageId;
  onSelect: (id: StageId) => void;
}

export function StageRail({ mask, current, onSelect }: RailProps) {
  return (
    <nav aria-label="Pipeline stages" className="border-b border-border bg-background p-3 lg:border-r lg:border-b-0">
      <ol className="grid grid-cols-5 gap-1 lg:grid-cols-1 lg:gap-2">
        {stages.map((stage, index) => {
          const enabled = Boolean(mask & stage.bit);
          return (
            <li key={stage.id}>
              <button type="button" aria-current={stage.id === current ? "step" : undefined}
                aria-label={`Stage ${index + 1}: ${stage.name}, ${enabled ? "on" : "off"}`}
                onClick={() => onSelect(stage.id)}
                className="group flex w-full items-center justify-center gap-3 rounded-xl border border-transparent p-3 text-left hover:bg-surface-muted aria-current:border-accent/40 aria-current:bg-accent-soft lg:justify-start">
                <span className="grid size-7 shrink-0 place-items-center rounded-full bg-surface font-mono text-xs ring-1 ring-border-strong group-aria-current:bg-accent group-aria-current:text-white">
                  {index + 1}
                </span>
                <span className="hidden flex-1 text-sm font-medium lg:block">{stage.name}</span>
                <span className={`hidden text-xs lg:block ${enabled ? "text-accent" : "text-muted"}`}>
                  {enabled ? "On" : "Off"}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
