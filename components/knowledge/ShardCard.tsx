import type { MouseEvent, ReactNode } from "react";
import { Database, FileText, FolderOpen, HardDrive, LockKeyhole } from "lucide-react";
import { Badge, Button, DropdownMenu, Tooltip } from "@/components/ui";
import { formatDate, type ShardItem, type ShardProps } from "./types";

function isControl(event: MouseEvent) {
  return event.target instanceof Element && event.target.closest("button, input, [role=menu]");
}

export function ShardSurface({
  shard, selected, onToggle, onAction, children, className,
}: ShardProps & { children: ReactNode; className: string }) {
  const appearance = selected
    ? "border-accent bg-accent-soft"
    : "border-border bg-surface hover:border-border-strong hover:shadow-sm";

  return (
    <article
      aria-label={shard.title}
      onClick={(event) => {
        if (!isControl(event)) onToggle();
      }}
      onDoubleClick={(event) => {
        if (!isControl(event)) onAction("open");
      }}
      className={`min-w-0 cursor-pointer rounded-xl border transition-colors ${appearance} ${className}`}
    >
      {children}
    </article>
  );
}

export function ShardCheckbox({ shard, selected, onToggle }: ShardProps) {
  return (
    <input type="checkbox" checked={selected} aria-label={`Select ${shard.title}`}
      onChange={onToggle} className="size-4 shrink-0 cursor-pointer accent-accent" />
  );
}

export function ShardMenu({ shard, onAction }: ShardProps) {
  return (
    <DropdownMenu label={`Actions for ${shard.title}`} items={[
      { label: "Open files", onSelect: () => onAction("open") },
      { label: "Rename", onSelect: () => onAction("rename") },
      shard.isEncrypted
        ? { label: "Unlock", onSelect: () => onAction("unlock") }
        : { label: "Lock", onSelect: () => onAction("lock") },
      { label: "Delete", variant: "danger", onSelect: () => onAction("delete") },
    ]} />
  );
}

export function ShardTitle({ shard, onAction }: ShardProps) {
  return (
    <div className="min-w-0 wrap-anywhere">
      <h2 className="font-semibold leading-snug tracking-tight [&>span]:max-w-full">
        <Tooltip content={shard.title}>
          <button className="line-clamp-2 cursor-pointer text-left hover:text-accent"
            onClick={() => onAction("open")}>{shard.title}</button>
        </Tooltip>
      </h2>
      <p className="mt-1 truncate font-mono text-xs text-muted" title={shard.id}>{shard.id}</p>
    </div>
  );
}

export function ShardStatus({ shard }: { shard: ShardItem }) {
  return (
    <Badge variant={shard.syncStatus === "Synced" ? "success" : "neutral"}>
      <span className="size-1.5 rounded-full bg-current" />{shard.syncStatus}
    </Badge>
  );
}

export function ShardCard(props: ShardProps) {
  const { shard, onAction } = props;
  return (
    <ShardSurface {...props} className="flex flex-col p-4 sm:p-5">
      <div className="mb-4 flex items-center gap-3">
        <div className="grid size-10 shrink-0 place-items-center rounded-xl bg-accent-soft text-accent">
          {shard.isEncrypted ? <LockKeyhole aria-label="Locked" size={19} /> : <Database size={19} />}
        </div>
        <Badge className="min-w-0"><span className="truncate">{shard.category}</span></Badge>
        <div className="ml-auto flex items-center gap-1">
          <ShardCheckbox {...props} />
          <ShardMenu {...props} />
        </div>
      </div>
      <ShardTitle {...props} />
      <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-2 pt-5 text-sm text-secondary">
        <span className="flex items-center gap-1.5">
          <FileText size={15} />{shard.docCount} {shard.docCount === 1 ? "document" : "documents"}
        </span>
        <span className="flex items-center gap-1.5 font-mono text-xs"><HardDrive size={15} />{shard.storageSize}</span>
      </div>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
        <ShardStatus shard={shard} />
        <Button variant="ghost" size="sm" className="text-accent!" onClick={() => onAction("open")}>
          <FolderOpen size={15} /> Open files
        </Button>
      </div>
      {shard.updatedAt && <p className="mt-1 text-xs text-muted">Updated {formatDate(shard.updatedAt)}</p>}
    </ShardSurface>
  );
}
