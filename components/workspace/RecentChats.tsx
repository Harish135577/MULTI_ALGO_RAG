import { useEffect, useRef, useState } from "react";
import { Check, MessageSquare, Pencil, Trash2, X } from "lucide-react";
import { ConfirmDialog, useToast } from "@/components/ui";
import { historyApi } from "./chatHistory";
import type { ChatSummary } from "./types";

export interface HistoryProps {
  activeId: string | null;
  revision: number;
  onSelect: (id: string | null) => void;
}

function calendarDay(date: Date) {
  return Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86400000;
}

function groupName(updated: string) {
  const days = calendarDay(new Date()) - calendarDay(new Date(updated));
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  return days <= 7 ? "Previous 7 days" : "Older";
}

const action = "grid size-7 shrink-0 place-items-center rounded-md text-muted hover:bg-surface hover:text-accent focus-visible:text-accent";

export function RecentChats({ activeId, revision, onSelect }: HistoryProps) {
  const [items, setItems] = useState<ChatSummary[] | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [failed, setFailed] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [deleting, setDeleting] = useState<ChatSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const mutation = useRef<AbortController | null>(null);
  const toast = useToast();

  useEffect(() => () => mutation.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    historyApi.list(controller.signal).then(rows => {
      if (controller.signal.aborted) return;
      setItems(rows);
      setFailed(false);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [revision, refresh]);

  async function save(id: string, name?: string) {
    if (mutation.current) return;
    const controller = new AbortController();
    mutation.current = controller;
    setBusy(true);
    try {
      if (name === undefined) await historyApi.remove(id, controller.signal);
      else await historyApi.update(id, { title: name }, controller.signal);
      if (controller.signal.aborted) return;
      setDeleting(null);
      setEditing(null);
      if (name === undefined && activeId === id) onSelect(null);
      setRefresh(value => value + 1);
    } catch {
      if (!controller.signal.aborted) toast("Could not update this chat. Try again.", "error");
    } finally {
      mutation.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const groups = new Map<string, ChatSummary[]>();
  for (const item of items ?? []) {
    const label = groupName(item.updated_at);
    const group = groups.get(label);
    if (group) group.push(item);
    else groups.set(label, [item]);
  }
  return (
    <section aria-label="Recent chats" className="mt-5 flex min-h-0 flex-1 flex-col border-t border-border pt-4">
      <h2 className="px-5 pb-3 text-sm font-semibold">Recent chats</h2>
      <div className="min-h-0 overflow-y-auto overscroll-contain px-3 pb-5">
        {failed ? (
          <button className="px-2 text-xs text-accent" onClick={() => setRefresh(value => value + 1)}>
            History unavailable. Retry
          </button>
        ) : !items?.length && (
          <p className="px-2 text-xs leading-5 text-muted">{items ? "Your chats will appear here." : "Loading chats…"}</p>
        )}
        {Array.from(groups, ([label, rows]) => (
          <div key={label} className="mb-4">
            <h3 className="mb-1 px-2 text-xs font-medium text-muted">{label}</h3>
            {rows.map(item => editing === item.id ? (
              <form key={item.id} className="flex items-center gap-1 py-1"
                onSubmit={event => { event.preventDefault(); if (title.trim()) void save(item.id, title.trim()); }}>
                <input autoFocus aria-label="Chat title" maxLength={120} value={title} disabled={busy}
                  onChange={event => setTitle(event.target.value)}
                  onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); setEditing(null); } }}
                  className="min-w-0 flex-1 rounded-md border border-accent bg-surface px-2 py-1 text-sm" />
                <button className={action} disabled={busy || !title.trim()} aria-label="Save title"><Check size={15} /></button>
                <button className={action} type="button" disabled={busy} aria-label="Cancel rename"
                  onClick={() => setEditing(null)}><X size={15} /></button>
              </form>
            ) : (
              <div key={item.id} className={`group flex items-center rounded-lg pr-1 ${activeId === item.id
                ? "bg-accent-soft text-accent" : "text-secondary hover:bg-surface-muted"}`}>
                <button className="flex h-10 min-w-0 flex-1 items-center gap-2 px-2 text-left text-sm"
                  title={item.title} aria-current={activeId === item.id ? "page" : undefined}
                  onClick={() => onSelect(item.id)}>
                  <MessageSquare size={14} className="shrink-0" /><span className="truncate">{item.title}</span>
                </button>
                <div className="flex group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:hover)]:opacity-0">
                  <button className={action} disabled={busy} aria-label={`Rename ${item.title}`}
                    onClick={() => { setEditing(item.id); setTitle(item.title); }}><Pencil size={14} /></button>
                  <button className={action + " hover:text-danger!"} disabled={busy} aria-label={`Delete ${item.title}`}
                    onClick={() => setDeleting(item)}><Trash2 size={14} /></button>
                </div>
              </div>
            ))}
          </div>
        ))}
      </div>
      {deleting && (
        <ConfirmDialog open title="Delete chat?" confirmLabel="Delete" loading={busy}
          description={`“${deleting.title}” and all its messages will be permanently deleted.`}
          onClose={() => { if (!busy) setDeleting(null); }} onConfirm={() => save(deleting.id)} />
      )}
    </section>
  );
}
