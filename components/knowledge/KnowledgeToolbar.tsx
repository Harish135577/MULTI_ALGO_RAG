import { ArrowDownWideNarrow, LayoutGrid, List } from "lucide-react";
import { Button, SearchInput } from "@/components/ui";
import { selectStyle, type ShardItem } from "./types";

export const initialFilters = { query: "", category: "", status: "", sort: "updated" };
type Filters = typeof initialFilters;

interface ToolbarProps {
  shards: ShardItem[];
  visibleCount: number;
  filters: Filters;
  onChange: (filters: Filters) => void;
  grid: boolean;
  onGrid: (grid: boolean) => void;
  selected: number;
  onClear: () => void;
}

export function KnowledgeToolbar({
  shards, visibleCount, filters, onChange, grid, onGrid, selected, onClear,
}: ToolbarProps) {
  function change(key: keyof Filters, value: string) {
    onChange({ ...filters, [key]: value });
  }

  const categories = Array.from(new Set(shards.map((item) => item.category))).sort();
  const statuses = Array.from(new Set(shards.map((item) => item.syncStatus))).sort();

  return (
    <section aria-label="Library controls" className="mb-4">
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="basis-full lg:max-w-md lg:flex-1">
          <SearchInput label="Search shards" placeholder="Search by name, ID or category"
            value={filters.query} onChange={(e) => change("query", e.target.value)}
            onClear={() => change("query", "")} />
        </div>
        <select aria-label="Category" className={`${selectStyle} flex-1 sm:max-w-44`}
          value={filters.category} onChange={(e) => change("category", e.target.value)}>
          <option value="">All categories</option>
          {categories.map((value) => <option key={value}>{value}</option>)}
        </select>
        <select aria-label="Sync status" className={`${selectStyle} flex-1 sm:max-w-40`}
          value={filters.status} onChange={(e) => change("status", e.target.value)}>
          <option value="">All statuses</option>
          {statuses.map((value) => <option key={value}>{value}</option>)}
        </select>
        <div className="flex w-full items-center justify-between gap-3 sm:ml-auto sm:w-auto">
          <div className="relative flex items-center">
            <ArrowDownWideNarrow className="pointer-events-none absolute left-3 text-muted" size={16} />
            <select aria-label="Sort shards" className={`${selectStyle} pl-9`}
              value={filters.sort} onChange={(e) => change("sort", e.target.value)}>
              <option value="updated">Last updated</option>
              <option value="name">Name (A–Z)</option>
              <option value="documents">Most documents</option>
            </select>
          </div>
          <div role="group" aria-label="View" className="flex rounded-lg border border-border-strong bg-surface p-1">
            {[LayoutGrid, List].map((Icon, i) => (
              <button key={i} aria-label={i ? "List view" : "Grid view"} aria-pressed={grid === (i === 0)}
                onClick={() => onGrid(i === 0)}
                className="rounded-md px-2 py-1.5 text-muted hover:text-foreground aria-pressed:bg-accent-soft aria-pressed:text-accent">
                <Icon size={18} />
              </button>
            ))}
          </div>
        </div>
      </div>
      {shards.length > 0 && (
        <div className="mt-2 flex h-8 items-center gap-2 text-xs text-secondary">
          <span>{visibleCount} of {shards.length} {shards.length === 1 ? "shard" : "shards"}</span>
          {selected > 0 && (
            <>
              <span className="border-l border-border-strong pl-2 font-medium text-accent">{selected} selected</span>
              <Button variant="ghost" size="sm" onClick={onClear}>Clear selection</Button>
            </>
          )}
        </div>
      )}
    </section>
  );
}
