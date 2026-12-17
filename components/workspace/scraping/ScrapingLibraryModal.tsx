import { useState } from "react";
import { Globe, Plus } from "lucide-react";
import { Button, ConfirmDialog, EmptyState, Modal, SearchInput, Skeleton, useToast } from "@/components/ui";
import type { Rack } from "../types";
import type { useSources } from "../useSources";
import { failureMessage, removeRack } from "./api";
import { CreateRackModal } from "./CreateRackModal";
import { RackCard } from "./RackCard";
import type { RackControls } from "./RackDetails";
import { RackTable } from "./RackTable";

interface Props {
  library: ReturnType<typeof useSources>["library"];
  onClose: () => void;
}

export function ScrapingLibraryModal({ library, onClose }: Props) {
  const { racks, rackIds, loading, error, actions } = library;
  const toast = useToast();
  const [pending, setPending] = useState<string[] | null>(null);
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [creating, setCreating] = useState(false);
  const [target, setTarget] = useState<Rack | null>(null);
  const [removing, setRemoving] = useState(false);

  const available = new Set(racks.map((rack) => rack.id));
  const ids = (pending ?? rackIds).filter((id) => available.has(id));
  const mounted = new Set(rackIds);
  const changed = ids.length !== mounted.size || ids.some((id) => !mounted.has(id));
  const statuses = new Set(racks.map((rack) => rack.status));
  if (status) statuses.add(status);
  const query = search.trim().toLowerCase();
  const visible = racks.filter((rack) => {
    if (status && rack.status !== status) return false;
    return rack.name.toLowerCase().includes(query) || rack.url.toLowerCase().includes(query);
  });

  const controls: RackControls = {
    mounted,
    selected: new Set(ids),
    crawls: actions.crawls,
    onSelect(id) {
      setPending(ids.includes(id) ? ids.filter((key) => key !== id) : [...ids, id]);
    },
    onCrawl: actions.crawl,
    onStatus: actions.changeStatus,
    onRemove: setTarget,
    onNotice: actions.setNotice,
  };

  function clearFilters() {
    setSearch("");
    setStatus("");
  }

  function created(rack: Rack) {
    library.addRack(rack);
    setPending([...ids, rack.id]);
    clearFilters();
    setCreating(false);
    actions.setNotice(`Created ${rack.name}. Apply to mount it in your workspace.`);
  }

  async function confirmRemoval() {
    if (!target || removing) return;
    setRemoving(true);
    try {
      await removeRack(target.id);
      library.discardRack(target.id);
      setPending(ids.filter((id) => id !== target.id));
      actions.setNotice(`Removed ${target.name}.`);
      toast(`Removed ${target.name}.`, "success");
    } catch (error) {
      const message = `Could not remove rack. ${failureMessage(error)}`;
      actions.setNotice(message);
      toast(message, "error");
    } finally {
      setTarget(null);
      setRemoving(false);
    }
  }

  const createButton = (
    <Button disabled={loading || !!error} onClick={() => setCreating(true)}>
      <Plus size={16} />Create rack
    </Button>
  );

  function results() {
    if (error) return <EmptyState title="Library unavailable" description={error}
      action={<Button onClick={library.refresh}>Retry</Button>} />;
    if (loading && !racks.length) return (
      <div role="status" className="space-y-3">
        <span className="sr-only">Loading racks</span>
        <Skeleton className="h-10" />
        <Skeleton className="h-20" />
        <Skeleton className="h-20" />
      </div>
    );
    if (!racks.length) return <EmptyState icon={<Globe />} title="No web racks yet"
      description="Create a rack to collect pages from a website." action={createButton} />;
    if (!visible.length) return <EmptyState title="No matching racks"
      action={<Button variant="outline" onClick={clearFilters}>Clear filters</Button>} />;
    return (
      <>
        <RackTable racks={visible} controls={controls} />
        <div className="grid min-w-0 gap-3 sm:grid-cols-2 lg:hidden">
          {visible.map((rack) => <RackCard key={rack.id} rack={rack} controls={controls} />)}
        </div>
      </>
    );
  }

  return (
    <>
      <Modal open title="Web scraping library" size="xl" onClose={onClose}
        footer={
          <>
            <div aria-live="polite" className="mr-auto w-full self-center text-sm font-medium sm:w-auto">
              {ids.length} selected
              {changed && <span className="ml-2 text-xs text-accent">Pending changes</span>}
            </div>
            <Button size="sm" variant="outline" onClick={onClose}>Cancel</Button>
            <Button size="sm" disabled={loading || !!error} onClick={() => {
              library.apply(ids);
              onClose();
            }}>Apply to workspace</Button>
          </>
        }>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-secondary">Manage web sources and select which ones to use in your workspace.</p>
          {racks.length > 0 && createButton}
        </div>
        {racks.length > 0 && (
          <div className="mb-4 grid gap-2 sm:grid-cols-[1fr_10rem]">
            <SearchInput label="Search racks" placeholder="Search name, domain or URL" value={search}
              onChange={(event) => setSearch(event.target.value)} onClear={() => setSearch("")} />
            <select aria-label="Filter by rack status" value={status} onChange={(event) => setStatus(event.target.value)}
              className="h-10 rounded-lg border border-border-strong bg-surface px-3 text-sm">
              <option value="">All statuses</option>
              {[...statuses].sort().map((value) => <option key={value}>{value}</option>)}
            </select>
          </div>
        )}
        {actions.notice && <p role="status" className="mb-3 text-sm text-secondary wrap-anywhere">{actions.notice}</p>}
        {results()}
      </Modal>
      {creating && <CreateRackModal onClose={() => setCreating(false)} onCreated={created} />}
      {target && (
        <ConfirmDialog open title="Remove rack?" confirmLabel="Remove rack" loading={removing}
          description={`Remove “${target.name}” from the library and workspace? This cannot be undone.`}
          onClose={() => { if (!removing) setTarget(null); }} onConfirm={confirmRemoval} />
      )}
    </>
  );
}
