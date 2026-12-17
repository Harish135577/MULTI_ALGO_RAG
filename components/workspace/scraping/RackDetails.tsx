import { ExternalLink, Link2, Play, RotateCcw } from "lucide-react";
import { Badge, Button, DropdownMenu, useToast, type MenuItem } from "@/components/ui";
import type { Rack } from "../types";
import { exportRack, webUrl } from "./api";
import type { CrawlState } from "./useRackActions";

export interface RackControls {
  mounted: ReadonlySet<string>;
  selected: ReadonlySet<string>;
  crawls: Record<string, CrawlState>;
  onSelect: (id: string) => void;
  onCrawl: (rack: Rack) => void;
  onStatus: (rack: Rack) => void;
  onRemove: (rack: Rack) => void;
  onNotice: (message: string) => void;
}

export interface RackProps {
  rack: Rack;
  controls: RackControls;
}

export function RackCheckbox({ rack, controls }: RackProps) {
  return (
    <input type="checkbox" className="size-4 shrink-0 cursor-pointer accent-accent"
      aria-label={`Select ${rack.name}`} checked={controls.selected.has(rack.id)}
      onChange={() => controls.onSelect(rack.id)} />
  );
}

export function RackName({ rack, controls }: RackProps) {
  const url = webUrl(rack.url);
  return (
    <div className="min-w-0 wrap-anywhere">
      <div className="font-semibold leading-5">{rack.name}</div>
      {url ? (
        <a href={url.href} title={rack.url} target="_blank" rel="noopener noreferrer"
          className="text-xs text-secondary hover:text-accent hover:underline">
          {url.host} <ExternalLink size={11} className="inline" />
        </a>
      ) : <span className="text-xs text-muted">{rack.url}</span>}
      {controls.mounted.has(rack.id) && (
        <div className="mt-1 flex items-center gap-1 text-xs font-medium text-accent">
          <Link2 size={13} />Mounted
        </div>
      )}
    </div>
  );
}

export function RackStatus({ status }: { status: string }) {
  return <Badge variant={status === "Active" ? "success" : "neutral"}>{status}</Badge>;
}

export function RackLimits({ rack }: { rack: Rack }) {
  const used = rack.usedBytes != null ? rack.usedBytes / (1024 * 1024) : rack.dataUsedMb;
  return (
    <div className="text-xs leading-5 tabular-nums">
      <div>{used != null && `${used.toLocaleString(undefined, { maximumFractionDigits: 3 })} / `}{rack.maxDataMb} MB total</div>
      <div className="text-secondary">{rack.maxFileSizeMb} MB per file</div>
    </div>
  );
}

export function LastCrawl({ date }: { date: Rack["lastCrawledAt"] }) {
  if (!date || Number.isNaN(Date.parse(date))) return null;
  const value = new Date(date);
  return (
    <time dateTime={date} title={value.toLocaleString()} className="text-xs tabular-nums">
      {value.toLocaleDateString(undefined, { dateStyle: "medium" })}
      <span className="block text-muted">{value.toLocaleTimeString(undefined, { timeStyle: "short" })}</span>
    </time>
  );
}

export function CrawlFeedback({ state }: { state?: CrawlState }) {
  if (!state || state.phase === "crawling") return null;
  const failed = state.phase === "failed";
  return (
    <p role="status" className={`text-xs leading-5 wrap-anywhere ${failed ? "text-danger" : "text-secondary"}`}>
      {failed && <strong>Failed · </strong>}{state.message}
    </p>
  );
}

export function RackActions({ rack, controls }: RackProps) {
  const toast = useToast();
  const state = controls.crawls[rack.id];
  const busy = state?.phase === "crawling";
  const failed = state?.phase === "failed";
  const url = webUrl(rack.url);

  async function copyUrl() {
    try {
      await navigator.clipboard.writeText(rack.url);
      controls.onNotice("URL copied to clipboard.");
      toast("URL copied to clipboard.", "success");
    } catch {
      const message = "Clipboard unavailable. Copy the link from the rack domain.";
      controls.onNotice(message);
      toast(message, "error");
    }
  }

  const items: MenuItem[] = [
    { label: "Export JSONL", onSelect: () => exportRack(rack.id, "jsonl") },
    { label: "Export CSV", onSelect: () => exportRack(rack.id, "csv") },
    { label: rack.status === "Active" ? "Pause rack" : "Enable rack", onSelect: () => controls.onStatus(rack) },
    { label: "Copy URL", onSelect: copyUrl },
  ];
  if (url) {
    items.push({ label: "Open URL", onSelect: () => window.open(url.href, "_blank", "noopener,noreferrer") });
  }
  items.push({ label: "Remove rack", variant: "danger", onSelect: () => controls.onRemove(rack) });

  return (
    <div className="flex items-center justify-end gap-1">
      <Button size="sm" variant="outline" loading={busy} onClick={() => controls.onCrawl(rack)}>
        {!busy && (failed ? <RotateCcw size={13} /> : <Play size={13} />)}
        {busy ? "Crawling" : failed ? "Retry crawl" : "Crawl now"}
      </Button>
      <div className="flex [&_[role=menu]]:max-h-[45dvh] [&_[role=menu]]:overflow-y-auto [&_[role=menuitem]:last-child]:mt-1 [&_[role=menuitem]:last-child]:border-t [&_[role=menuitem]:last-child]:border-border"
        onFocusCapture={(event) => {
          const menu = event.target.closest('[role="menu"]');
          if (menu && !menu.contains(event.relatedTarget)) menu.scrollIntoView({ block: "nearest" });
        }}>
        <DropdownMenu label={`Actions for ${rack.name}`} items={items} />
      </div>
    </div>
  );
}
