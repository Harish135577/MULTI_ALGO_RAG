"use client";

import { useState } from "react";
import { AlertCircle, Clipboard, FolderOpen, Plus, SearchX, UploadCloud } from "lucide-react";
import { Badge, Button, ConfirmDialog, EmptyState, Skeleton } from "@/components/ui";
import { FileExplorerModal } from "@/components/knowledge/FileExplorerModal";
import { KnowledgeHeader } from "@/components/knowledge/KnowledgeHeader";
import { initialFilters, KnowledgeToolbar } from "@/components/knowledge/KnowledgeToolbar";
import { ShardCard } from "@/components/knowledge/ShardCard";
import { ShardFormModal } from "@/components/knowledge/ShardFormModal";
import { ShardListRow } from "@/components/knowledge/ShardListRow";
import { AutoUploadModal, ManageLibraryModal } from "@/components/knowledge/UploadModals";
import { WorkspaceActionBar } from "@/components/knowledge/WorkspaceActionBar";
import { deleteShard, getShards, updateShard } from "@/components/knowledge/api";
import { useCollection, useMutation } from "@/components/knowledge/hooks";
import { timestamp, type ShardAction, type ShardDocument, type ShardItem } from "@/components/knowledge/types";

type Dialog = "create" | "manage" | "auto" | { action: ShardAction; shard: ShardItem } | null;

const gridLayout = "grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3 min-[82.5rem]:grid-cols-4";

export default function KnowledgeSources() {
  const library = useCollection(getShards);
  const { run, busy } = useMutation();
  const [selection, setSelection] = useState<string[]>([]);
  const [copied, setCopied] = useState<ShardDocument | null>(null);
  const [filters, setFilters] = useState(initialFilters);
  const [grid, setGrid] = useState(true);
  const [dialog, setDialog] = useState<Dialog>(null);

  const unlocked = library.items.filter((shard) => !shard.isEncrypted);
  const available = new Set(unlocked.map((shard) => shard.id));
  const selected = selection.filter((id) => available.has(id));
  const clipboard = copied && available.has(copied.shardId) ? copied : null;
  const query = filters.query.trim().toLowerCase();
  const visible = library.items.filter((shard) => {
    if (filters.category && shard.category !== filters.category) return false;
    if (filters.status && shard.syncStatus !== filters.status) return false;
    return [shard.id, shard.title, shard.category].some((field) => field.toLowerCase().includes(query));
  });

  visible.sort((a, b) => {
    if (filters.sort === "documents") return b.docCount - a.docCount;
    if (filters.sort === "name") return a.title.localeCompare(b.title);
    return timestamp(b.updatedAt) - timestamp(a.updatedAt);
  });

  const activeDialog = typeof dialog === "object" ? dialog : null;
  const action = activeDialog?.action;
  const target = activeDialog?.shard;
  const current = library.items.find((item) => item.id === target?.id);
  const Shard = grid ? ShardCard : ShardListRow;

  function close() {
    setDialog(null);
  }

  function clear() {
    setSelection([]);
  }

  function toggle(shard: ShardItem) {
    if (shard.isEncrypted) {
      setDialog({ action: "unlock", shard });
      return;
    }
    setSelection((ids) => ids.includes(shard.id)
      ? ids.filter((id) => id !== shard.id)
      : [...ids, shard.id]);
  }

  function save(item: ShardItem) {
    if (dialog === "create") {
      if (!item.isEncrypted) setSelection((ids) => [...ids, item.id]);
      setFilters(initialFilters);
    }
    close();
    library.refresh();
  }

  function confirmAction() {
    if (!target) return;
    void run(async () => {
      if (action === "delete") {
        await deleteShard(target.id);
      } else {
        await updateShard(target.id, { isEncrypted: action === "lock" });
      }
      if (action !== "unlock") {
        setSelection((ids) => ids.filter((id) => id !== target.id));
        if (copied?.shardId === target.id) setCopied(null);
      }
      library.refresh();
      return action === "delete" ? "Shard deleted." : action === "lock" ? "Shard locked." : "Shard unlocked.";
    });
    close();
  }

  function content() {
    if (library.loading && !library.items.length) {
      return (
        <div className={gridLayout} role="status" aria-label="Loading shards">
          {Array.from({ length: 8 }, (_, index) => <Skeleton key={index} className="h-64 rounded-xl" />)}
        </div>
      );
    }
    if (library.error) {
      return (
        <EmptyState icon={<AlertCircle className="text-danger" />} title="Unable to load your library"
          description={library.error} action={<Button onClick={library.refresh}>Retry</Button>} />
      );
    }
    if (!library.items.length) {
      return (
        <div className="rounded-2xl border border-dashed border-border-strong bg-surface py-10">
          <EmptyState
            icon={<span className="grid size-16 place-items-center rounded-2xl bg-accent-soft text-accent"><FolderOpen size={30} /></span>}
            title="Add your first knowledge source"
            description="Create a shard to group related documents, or let AMFS organize your files by topic."
            action={
              <div className="mt-3 flex flex-wrap justify-center gap-2">
                <Button variant="outline" onClick={() => setDialog("auto")}><UploadCloud size={16} />Auto-upload</Button>
                <Button onClick={() => setDialog("create")}><Plus size={16} />Add shard</Button>
              </div>
            }
          />
        </div>
      );
    }
    if (!visible.length) {
      return (
        <EmptyState icon={<SearchX />} title="No matching shards" description="Try another name, ID or category."
          action={<Button variant="outline" onClick={() => setFilters(initialFilters)}>Clear filters</Button>} />
      );
    }
    return (
      <div className={grid ? gridLayout : "grid gap-2"}>
        {visible.map((shard) => (
          <Shard key={shard.id} shard={shard} selected={selected.includes(shard.id)}
            onToggle={() => toggle(shard)}
            onAction={(action) => setDialog({
              action: action === "open" && shard.isEncrypted ? "unlock" : action,
              shard,
            })} />
        ))}
      </div>
    );
  }

  return (
    <div className="flex min-h-dvh flex-col bg-background font-sans text-foreground">
      <KnowledgeHeader onAutoUpload={() => setDialog("auto")} onManage={() => setDialog("manage")}
        onCreate={() => setDialog("create")} />
      <main className="mx-auto w-full max-w-[1360px] px-4 pt-8 pb-28 sm:px-6 lg:px-8 lg:pt-10">
        <div className="mb-6">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Knowledge sources</h1>
            {!library.loading && !library.error && (
              <Badge variant="accent">{library.items.length} {library.items.length === 1 ? "shard" : "shards"}</Badge>
            )}
          </div>
          <p className="mt-2 text-sm text-secondary">Select shards for your workspace or open a shard to manage its files.</p>
        </div>
        <KnowledgeToolbar shards={library.items} visibleCount={visible.length} filters={filters} onChange={setFilters} grid={grid}
          onGrid={setGrid} selected={selected.length} onClear={clear} />
        {clipboard && (
          <div className="mb-4 flex items-center gap-2 rounded-lg bg-accent-soft px-3 py-2 text-sm">
            <Clipboard size={16} className="shrink-0 text-accent" />
            <span className="mr-auto wrap-anywhere">Copied {clipboard.filename}. Open a shard to paste.</span>
            <Button size="sm" variant="ghost" onClick={() => setCopied(null)}>Clear</Button>
          </div>
        )}
        <section aria-label="Shards" aria-busy={library.loading}>{content()}</section>
      </main>
      <WorkspaceActionBar ids={selected} onClear={clear} />

      {dialog === "auto" && <AutoUploadModal onClose={close} onRefresh={library.refresh} />}
      {dialog === "manage" && (
        <ManageLibraryModal shards={library.items} onClose={close} onRefresh={library.refresh}
          onAutoUpload={() => setDialog("auto")} onSelectAll={() => { setSelection([...available]); close(); }} />
      )}
      {(dialog === "create" || action === "rename") && (
        <ShardFormModal shard={target ?? undefined} onClose={close} onSave={save} />
      )}
      {action === "open" && current && !current.isEncrypted && (
        <FileExplorerModal shard={current} copied={clipboard} onCopy={setCopied} onClose={close}
          onRefresh={library.refresh} onDeleteShard={() => setDialog({ action: "delete", shard: current })} />
      )}
      {target && action === "delete" && (
        <ConfirmDialog open title="Delete shard?" description={`Delete “${target.title}” and all its files? This cannot be undone.`}
          confirmLabel="Delete shard" onClose={close} onConfirm={confirmAction} loading={busy} />
      )}
      {target && (action === "lock" || action === "unlock") && (
        <ConfirmDialog open variant="primary" title={action === "lock" ? "Lock shard?" : "Unlock shard?"}
          description={action === "lock"
            ? `Locking “${target.title}” removes it from your selection and global routing.`
            : `Unlock “${target.title}” for file access, selection and global routing?`}
          confirmLabel={action === "lock" ? "Lock shard" : "Unlock shard"}
          onClose={close} onConfirm={confirmAction} loading={busy} />
      )}
    </div>
  );
}
