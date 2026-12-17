import { useState } from "react";
import { Button, Input, Modal } from "@/components/ui";
import { createShard, updateShard } from "./api";
import { useMutation } from "./hooks";
import type { ShardItem } from "./types";

interface FormProps {
  shard?: ShardItem;
  onClose: () => void;
  onSave: (item: ShardItem) => void;
}

export function ShardFormModal({ shard, onClose, onSave }: FormProps) {
  const [title, setTitle] = useState(shard?.title ?? "");
  const [category, setCategory] = useState("");
  const [locked, setLocked] = useState(false);
  const { run, busy, error } = useMutation();

  async function save() {
    const name = title.trim();
    const item = shard
      ? await updateShard(shard.id, { title: name })
      : await createShard({ title: name, category: category.trim() || "General", isEncrypted: locked });
    onSave(item);
    return shard ? "Shard renamed." : "Shard created.";
  }

  return (
    <Modal open title={shard ? "Rename shard" : "Add shard"} onClose={() => !busy && onClose()}
      footer={
        <>
          <Button variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button form="shard-form" type="submit" loading={busy} disabled={!title.trim()}>
            {shard ? "Save changes" : "Add shard"}
          </Button>
        </>
      }>
      <form id="shard-form" className="space-y-5" onSubmit={(event) => {
        event.preventDefault();
        if (title.trim()) void run(save);
      }}>
        <div><Input required label="Shard name" value={title} onChange={(e) => setTitle(e.target.value)} /></div>
        {!shard && (
          <>
            <div><Input label="Category" placeholder="General" value={category} onChange={(e) => setCategory(e.target.value)} /></div>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={locked} className="size-4 accent-accent"
                onChange={(e) => setLocked(e.target.checked)} />
              Create as a locked shard
            </label>
          </>
        )}
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      </form>
    </Modal>
  );
}
