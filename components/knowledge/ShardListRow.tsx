import { FolderOpen, LockKeyhole } from "lucide-react";
import { Badge, Button } from "@/components/ui";
import { ShardCheckbox, ShardMenu, ShardStatus, ShardSurface, ShardTitle } from "./ShardCard";
import { formatDate, type ShardProps } from "./types";

export function ShardListRow(props: ShardProps) {
  const { shard, onAction } = props;
  return (
    <ShardSurface {...props} className="flex flex-wrap items-center gap-3 px-4 py-3 lg:flex-nowrap lg:gap-5">
      <ShardCheckbox {...props} />
      {shard.isEncrypted && <LockKeyhole size={16} aria-label="Locked" className="text-muted" />}
      <div className="min-w-0 flex-1"><ShardTitle {...props} /></div>
      <div className="order-last flex w-full flex-wrap items-center gap-3 text-sm text-secondary lg:order-none lg:w-auto">
        <Badge className="max-w-36"><span className="truncate">{shard.category}</span></Badge>
        <span className="lg:w-28">{shard.docCount} {shard.docCount === 1 ? "document" : "documents"}</span>
        <span className="font-mono text-xs lg:w-24">{shard.storageSize}</span>
        <ShardStatus shard={shard} />
        {shard.updatedAt && <span className="text-xs text-muted">Updated {formatDate(shard.updatedAt)}</span>}
      </div>
      <Button variant="outline" size="sm" onClick={() => onAction("open")} aria-label="Open files">
        <FolderOpen size={15} /><span className="hidden sm:inline">Open files</span>
      </Button>
      <ShardMenu {...props} />
    </ShardSurface>
  );
}
