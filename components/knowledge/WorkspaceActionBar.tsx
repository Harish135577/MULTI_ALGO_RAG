import { useTransition } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Layers } from "lucide-react";
import { Button } from "@/components/ui";

export function WorkspaceActionBar({ ids, onClear }: { ids: string[]; onClear: () => void }) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  function launch() {
    const url = ids.length
      ? `/workspace?shards=${ids.map(encodeURIComponent).join(",")}`
      : "/workspace?mode=scraping_only";
    startTransition(() => router.push(url));
  }

  return (
    <footer className="sticky bottom-0 z-30 mt-auto border-t border-border bg-surface">
      <div className="mx-auto flex max-w-[1360px] flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 sm:px-6 lg:px-8">
        <Layers className="hidden text-accent sm:block" size={20} />
        <div className="mr-auto flex items-center gap-1 sm:mr-0">
          <span aria-live="polite" className="text-sm font-semibold">
            {ids.length} <span className="hidden sm:inline">{ids.length === 1 ? "shard" : "shards"} </span>selected
          </span>
          {ids.length > 0 && (
            <Button size="sm" variant="ghost" className="max-sm:px-1!" onClick={onClear}>
              Clear<span className="max-sm:sr-only"> selection</span>
            </Button>
          )}
        </div>
        <p className="order-last w-full text-xs text-secondary md:order-none md:mr-auto md:w-auto md:flex-1">
          {ids.length ? "Selected shards will be mounted in the workspace."
            : "Use web scraping only, or unmount all racks for global GAS² auto-routing."}
        </p>
        <Button className="max-sm:px-2!" loading={pending} onClick={launch}>
          Open workspace <ArrowRight size={16} className="max-sm:hidden" />
        </Button>
      </div>
    </footer>
  );
}
