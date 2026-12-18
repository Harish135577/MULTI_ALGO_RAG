import { Badge } from "@/components/ui";
import type { LiveId, Stage } from "./stages";

interface InspectorProps {
  stage: Stage;
  enabled: boolean;
  selected: readonly LiveId[];
  onAlgorithm: (id: LiveId) => void;
  onToggle: () => void;
}

export function StageInspector({ stage, enabled, onToggle, selected, onAlgorithm }: InspectorProps) {
  return (
    <section aria-labelledby="stage-title" className="min-w-0 space-y-5 p-5 sm:p-7">
      <div className="flex items-center justify-between gap-3">
        <h3 id="stage-title" className="text-lg font-semibold tracking-tight">{stage.name}</h3>
        <button type="button" role="switch" aria-checked={enabled} aria-label={`Enable ${stage.name}`}
          onClick={onToggle} className="flex items-center gap-2 text-sm font-medium">
          {enabled ? "On" : "Off"}
          <span className={`flex h-6 w-11 items-center rounded-full p-1 ${enabled ? "bg-accent" : "bg-border-strong"}`}>
            <span className={`size-4 rounded-full bg-white shadow-sm transition-transform ${enabled ? "translate-x-5" : ""}`} />
          </span>
        </button>
      </div>
      <p className="text-sm leading-6 text-secondary">{stage.purpose}</p>
      <fieldset className="space-y-2">
        <legend className="mb-3 text-xs font-medium text-secondary">Select the algorithms to run in this stage.</legend>
        {stage.algorithms.map(({ id, label, status }) => (
          <label key={id} className="flex items-center gap-3 rounded-xl border border-border bg-surface p-3">
            <input type="checkbox" disabled={!enabled || status === "planned"}
              checked={enabled && status === "live" && selected.includes(id)}
              onChange={() => { if (status === "live") onAlgorithm(id); }} className="size-4 accent-accent" />
            <span className="flex-1 text-sm font-medium">
              {label}
              {(id === "hyde" || id === "multi_query" || id === "self_critique") && (
                <span className="mt-1 block text-xs font-normal text-secondary">
                  1 extra LLM call if budget allows · Online BYOK may be faster
                </span>
              )}
            </span>
            <Badge variant={status === "live" && enabled ? "accent" : "neutral"}>
              {status === "planned" ? "Planned" : enabled ? "Live" : "Off"}
            </Badge>
          </label>
        ))}
      </fieldset>
    </section>
  );
}
