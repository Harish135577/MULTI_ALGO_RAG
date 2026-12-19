import { useState } from "react";
import { CheckCheck, FolderUp, RefreshCw, UploadCloud } from "lucide-react";
import { Badge, Button, Input, Modal } from "@/components/ui";
import { autoUpload, uploadFile } from "./api";
import { useMutation } from "./hooks";
import { selectStyle, type AutoRouteResult, type ShardItem } from "./types";

export const fileTypes = ".pdf,.docx,.pptx,.xlsx,.xls,.csv,.txt,.md,.json,.yaml,.yml,.html,.htm,.xml,.tex,.rtf,.epub,.eml,.msg,.zip,.png,.jpg,.jpeg,.webp,.heic,.bmp,.tiff";

interface UploadProps {
  onClose: () => void;
  onRefresh: () => void;
}

interface LibraryProps extends UploadProps {
  shards: ShardItem[];
  onSelectAll: () => void;
  onAutoUpload: () => void;
}

export function ManageLibraryModal({ shards, onClose, onRefresh, onSelectAll, onAutoUpload }: LibraryProps) {
  const [target, setTarget] = useState(shards[0]?.id ?? "");
  const [file, setFile] = useState<File>();
  const { busy, error, run } = useMutation();

  function upload() {
    if (!file || !target) return;
    void run(async () => {
      const data = await uploadFile(target, file);
      onRefresh();
      onClose();
      return `Uploaded ${file.name}. Indexed ${data.chunks_stored} chunks.`;
    });
  }

  return (
    <Modal open title="Manage library" onClose={() => !busy && onClose()}
      footer={
        <>
          <Button variant="outline" onClick={onClose} disabled={busy}>Close</Button>
          <Button loading={busy} disabled={!file || !target} onClick={upload}>Upload to shard</Button>
        </>
      }>
      <div className="grid gap-1 border-b border-border pb-4">
        <Button disabled={busy} variant="ghost" className="justify-start!" onClick={onAutoUpload}>
          <UploadCloud size={16} /> Auto-upload
        </Button>
        <Button disabled={busy} variant="ghost" className="justify-start!" onClick={onSelectAll}>
          <CheckCheck size={16} /> Select all unlocked shards
        </Button>
        <Button disabled={busy} variant="ghost" className="justify-start!" onClick={() => { onRefresh(); onClose(); }}>
          <RefreshCw size={16} /> Sync library
        </Button>
      </div>
      <h3 className="mb-3 mt-5 font-semibold">Manual upload</h3>
      {shards.length ? (
        <div className="grid gap-4">
          <label className="grid gap-1.5 text-sm font-medium">
            Target shard
            <select className={selectStyle} value={target} onChange={(e) => setTarget(e.target.value)}>
              {shards.map((item) => <option key={item.id} value={item.id}>{item.title} · {item.category}{item.isEncrypted && " (locked)"}</option>)}
            </select>
          </label>
          <div><Input label="Select file" type="file" accept={fileTypes} className="py-2 file:mr-3 file:text-accent"
            onChange={(e) => setFile(e.target.files?.[0])} /></div>
        </div>
      ) : <p className="text-sm text-secondary">Add a shard to upload directly.</p>}
      {error && <p role="alert" className="mt-3 text-sm text-danger">{error}</p>}
    </Modal>
  );
}

const actionLabels: Record<string, string> = {
  AUTO_CREATED_SHARD: "New shard",
  AUTO_ROUTED: "Routed",
  SKIPPED_DUPLICATE: "Duplicate",
  NEEDS_REVIEW: "Needs review",
  UNASSIGNED_LOW_CONFIDENCE: "Unassigned",
};

export function AutoUploadModal({ onClose, onRefresh }: UploadProps) {
  const [files, setFiles] = useState<File[]>([]);
  const [create, setCreate] = useState(true);
  const [results, setResults] = useState<AutoRouteResult[]>([]);
  const { busy, error, run } = useMutation();

  async function upload() {
    setResults([]);
    for (const file of files) {
      let result: AutoRouteResult;
      try {
        const data = await autoUpload([file], create);
        if (!data.results[0]) throw new Error("Missing upload result.");
        result = data.results[0];
      } catch (cause) {
        result = {
          filename: file.name, action: "FAILED", confidence: 0, chunks_stored: 0,
          error: cause instanceof Error ? cause.message : "Upload failed.",
        };
      }
      setResults(previous => [...previous, result]);
    }
    setFiles([]);
    onRefresh();
    return "Routing report available.";
  }

  return (
    <Modal open title="Auto-upload" onClose={() => !busy && onClose()}
      footer={
        <>
          <Button variant="outline" disabled={busy} onClick={onClose}>Close</Button>
          <Button loading={busy} disabled={!files.length} onClick={() => run(upload)}>
            {busy ? "Processing…" : "Upload and route"}
          </Button>
        </>
      }>
      <p className="mb-4 text-sm text-secondary">AMFS matches each file to a shard based on its content.</p>
      <label className="flex cursor-pointer flex-col items-center gap-2 rounded-xl border border-dashed border-border-strong bg-surface-muted p-6 text-center text-sm focus-within:ring-2 focus-within:ring-accent">
        <FolderUp className="text-accent" />
        <span className="font-medium">{files.length ? "Change files" : "Choose files"}</span>
        <span className="text-xs text-muted">PDF, DOCX, XLSX, CSV, TXT, MD</span>
        <input className="sr-only" multiple type="file" accept=".pdf,.docx,.xlsx,.csv,.txt,.md"
          disabled={busy} onChange={(e) => {
            setFiles(Array.from(e.target.files ?? []));
            setResults([]);
            e.target.value = "";
          }} />
      </label>
      {busy && files[results.length] && (
        <p role="status" className="mt-3 text-sm wrap-anywhere">
          Processing {results.length + 1} / {files.length}: {files[results.length].name}
        </p>
      )}
      {!busy && files.length > 0 && <p className="mt-3 text-sm wrap-anywhere">{files.map((file) => file.name).join(", ")}</p>}
      <label className="mt-4 flex items-center gap-2 text-sm">
        <input type="checkbox" className="size-4 accent-accent" checked={create} disabled={busy}
          onChange={(e) => setCreate(e.target.checked)} />
        Create shards for new topics
      </label>
      {error && <p role="alert" className="mt-3 text-sm text-danger">{error}</p>}
      {results.length > 0 && (
        <section aria-live="polite" className="mt-6">
          <h3 className="mb-2 font-semibold">Routing report</h3>
          {results.map((item, index) => (
            <div key={index} className="border-t border-border py-3 text-sm wrap-anywhere">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong>{item.filename}</strong>
                <Badge variant={item.error ? "danger" : "neutral"}>{item.error ? "Error" : actionLabels[item.action] ?? item.action}</Badge>
              </div>
              {item.warning && <p>{item.warning}</p>}
              {item.error ? <p className="text-danger">{item.error}</p> : (
                <p className="text-secondary">
                  {item.shard_title && `${item.shard_title} · `}{item.chunks_stored} chunks · {(item.confidence * 100).toFixed(1)}% confidence
                </p>
              )}
            </div>
          ))}
        </section>
      )}
    </Modal>
  );
}
