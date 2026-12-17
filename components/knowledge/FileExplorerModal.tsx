import { useCallback, useRef, useState } from "react";
import { ClipboardPaste, Copy, FileText, FolderOpen, RefreshCw, Trash2, Upload } from "lucide-react";
import { Badge, Button, ConfirmDialog, EmptyState, Modal, SearchInput, Skeleton } from "@/components/ui";
import { copyDocument, deleteDocument, getDocuments, uploadFile } from "./api";
import { useCollection, useMutation } from "./hooks";
import { formatDate, formatSize, selectStyle, type ShardDocument, type ShardItem } from "./types";
import { fileTypes } from "./UploadModals";

interface ExplorerProps {
  shard: ShardItem;
  copied: ShardDocument | null;
  onCopy: (doc: ShardDocument | null) => void;
  onRefresh: () => void;
  onDeleteShard: () => void;
  onClose: () => void;
}

export function FileExplorerModal({ shard, copied, onCopy, onRefresh, onDeleteShard, onClose }: ExplorerProps) {
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [deleting, setDeleting] = useState<ShardDocument | null>(null);
  const [notice, setNotice] = useState("");
  const load = useCallback((signal: AbortSignal) => getDocuments(shard.id, signal), [shard.id]);
  const docs = useCollection(load);
  const { busy, error, run } = useMutation();
  const statuses = Array.from(new Set(docs.items.map((item) => item.status))).sort();
  const search = query.trim().toLowerCase();
  const visible = docs.items.filter((doc) =>
    (!status || doc.status === status) &&
    [doc.filename, doc.fileType, doc.routingStatus].some((value) => value.toLowerCase().includes(search))
  );

  function refresh() {
    docs.refresh();
    onRefresh();
  }

  function changed(message: string) {
    setNotice(message);
    setQuery("");
    setStatus("");
    refresh();
    return message;
  }

  function upload(file: File) {
    void run(async () => {
      const result = await uploadFile(shard.id, file);
      return changed(`Uploaded ${file.name}. Indexed ${result.chunks_stored} chunks.`);
    });
  }

  function paste() {
    if (!copied) return;
    void run(async () => {
      const result = await copyDocument(copied.id, shard.id);
      return changed(`Pasted ${result.filename} with ${result.chunks_copied} chunks.`);
    });
  }

  function remove() {
    if (!deleting) return;
    setDeleting(null);
    void run(async () => {
      await deleteDocument(deleting.id);
      if (copied?.id === deleting.id) onCopy(null);
      return changed(`Deleted ${deleting.filename}.`);
    });
  }

  return (
    <>
      <Modal open size="xl" title={`Files · ${shard.title}`} onClose={() => !busy && onClose()}
        footer={
          <>
            <Button variant="ghost" className="mr-auto text-danger!" disabled={busy} onClick={onDeleteShard}>
              <Trash2 size={16} /> Delete shard
            </Button>
            <Button variant="outline" disabled={busy} onClick={onClose}>Done</Button>
          </>
        }>
        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm text-secondary">
          <Badge>{shard.category}</Badge>
          <span>{shard.docCount} documents · <span className="font-mono">{shard.storageSize}</span></span>
          <Button variant="ghost" size="icon" aria-label="Refresh files" disabled={busy || docs.loading} onClick={refresh}>
            <RefreshCw size={16} />
          </Button>
        </div>
        <div className="flex flex-wrap gap-2">
          <div className="min-w-44 flex-1">
            <SearchInput label="Filter files" placeholder="Search files or types" value={query}
              onChange={(e) => setQuery(e.target.value)} onClear={() => setQuery("")} />
          </div>
          <select className={selectStyle} aria-label="File status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            {statuses.map((value) => <option key={value}>{value}</option>)}
          </select>
          <Button variant="outline" disabled={!copied || busy} onClick={paste}>
            <ClipboardPaste size={16} />Paste file
          </Button>
          <input ref={input} hidden type="file" accept={fileTypes} onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) upload(file);
            e.target.value = "";
          }} />
          <Button disabled={busy} onClick={() => input.current?.click()}><Upload size={16} />Upload file</Button>
        </div>
        {copied && (
          <div className="mt-3 flex items-center justify-between rounded-lg bg-accent-soft px-3 py-2 text-sm">
            <span className="wrap-anywhere">Copied {copied.filename}. Paste here or open another shard.</span>
            <Button size="sm" variant="ghost" onClick={() => onCopy(null)}>Clear</Button>
          </div>
        )}
        <p role="status" className={`mt-3 text-sm wrap-anywhere ${error ? "text-danger" : "text-secondary"}`}>
          {busy ? "Updating files…" : error || notice}
        </p>
        {docs.loading ? (
          <div role="status" aria-label="Loading files" className="grid gap-2">
            {[0, 1, 2].map((i) => <Skeleton key={i} className="h-14" />)}
          </div>
        ) : docs.error ? (
          <EmptyState title="Unable to load files" description={docs.error} action={<Button onClick={refresh}>Retry</Button>} />
        ) : !visible.length ? (
          <EmptyState icon={<FolderOpen />} title={docs.items.length ? "No matching files" : "This shard is empty"}
            action={docs.items.length
              ? <Button variant="outline" onClick={() => { setQuery(""); setStatus(""); }}>Clear filters</Button>
              : <Button disabled={busy} onClick={() => input.current?.click()}>Upload first file</Button>} />
        ) : (
          <div className="mt-4 overflow-x-auto rounded-xl border border-border">
            <table className="w-full min-w-[660px] text-left text-sm">
              <thead className="bg-surface-muted text-xs text-secondary">
                <tr>{["File", "Size", "Routing", "Status", "Actions"].map((name) =>
                  <th key={name} scope="col" className="p-3 font-medium">{name}</th>)}</tr>
              </thead>
              <tbody>
                {visible.map((doc) => (
                  <tr key={doc.id} className="border-t border-border hover:bg-surface-muted">
                    <td className="max-w-72 p-3 wrap-anywhere">
                      <div className="flex gap-2 font-medium"><FileText size={16} className="mt-0.5 shrink-0 text-muted" />{doc.filename}</div>
                      <div className="mt-1 text-xs text-muted">{doc.fileType} · {formatDate(doc.createdAt, true)}</div>
                    </td>
                    <td className="p-3 font-mono text-xs whitespace-nowrap">{formatSize(doc.fileSize)}</td>
                    <td className="p-3 text-xs">
                      {doc.routingStatus}
                      {doc.routingConfidence != null && <div className="font-mono text-muted">{(doc.routingConfidence * 100).toFixed(1)}%</div>}
                    </td>
                    <td className="p-3"><Badge>{doc.status}</Badge></td>
                    <td className="p-2">
                      <div className="flex">
                        <Button size="sm" variant="ghost" disabled={busy} onClick={() => onCopy(doc)}>
                          <Copy size={15} />{copied?.id === doc.id ? "Copied" : "Copy"}
                        </Button>
                        <Button size="sm" variant="ghost" className="text-danger!" aria-label={`Delete ${doc.filename}`}
                          disabled={busy} onClick={() => setDeleting(doc)}><Trash2 size={15} /></Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Modal>
      {deleting && (
        <ConfirmDialog open title="Delete file?" description={`Delete “${deleting.filename}” and its indexed chunks from this shard?`}
          confirmLabel="Delete file" onConfirm={remove} onClose={() => setDeleting(null)} />
      )}
    </>
  );
}
