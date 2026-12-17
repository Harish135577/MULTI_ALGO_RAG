import { useState, type MouseEvent } from "react";
import { LucideIcon } from "@/components/LucideIcon";
import { useToast } from "@/components/ui";
import { API_BASE } from "@/lib/api";
import type { Rack } from "./types";
import type { useSources } from "./useSources";

type OutputFormat = 'Markdown (.md)' | 'JSON (JSONB)' | 'CSV / JSONL';

const OUTPUT_FORMATS: { value: OutputFormat; hint: string }[] = [
  { value: 'Markdown (.md)', hint: 'Clean text, headings & tables for LLM context' },
  { value: 'JSON (JSONB)', hint: 'Structured metadata, provenance & JSON-LD' },
  { value: 'CSV / JSONL', hint: 'Flat rows for Excel, BI & fine-tuning exports' },
];

interface LibraryProps {
  library: ReturnType<typeof useSources>["library"];
  open: boolean;
  onClose: () => void;
}

export function LegacyScrapingModals({ library, open, onClose }: LibraryProps) {
  const {
    racks, setRacks, rackIds: mountedRackIds, setSelection, toggleRack: toggleMountRack,
    loading: loadingRacks, error, refresh,
  } = library;
  const toast = useToast();
  const [crawlingRackId, setCrawlingRackId] = useState<string | null>(null);
  const [crawlNotice, setCrawlNotice] = useState<string | null>(null);

  const [showAddRackModal, setShowAddRackModal] = useState(false);

  const [newRackName, setNewRackName] = useState('');
  const [newRackUrl, setNewRackUrl] = useState('');
  const [newMaxDataSize, setNewMaxDataSize] = useState('500');
  const [newMaxFileSize, setNewMaxFileSize] = useState('10');
  const [newOutputFormat, setNewOutputFormat] = useState<OutputFormat>('Markdown (.md)');

  const handleCreateRack = async () => {
    if (!newRackName.trim() || !newRackUrl.trim()) return;
    const parsedDataMb = parseFloat(String(newMaxDataSize).replace(/[^\d.]/g, '')) || 500;
    const parsedFileMb = parseFloat(String(newMaxFileSize).replace(/[^\d.]/g, '')) || 10;

    try {
      const res = await fetch(`${API_BASE}/api/racks`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: newRackName.trim(),
          url: newRackUrl.trim(),
          maxDataMb: parsedDataMb,
          maxFileSizeMb: parsedFileMb,
          outputFormat: newOutputFormat,
        }),
      });
      if (!res.ok) throw new Error();
      const created: Rack = await res.json();
      setRacks((prev) => [created, ...prev]);
      setSelection((prev) => [...(prev ?? []), created.id]);
      setNewRackName('');
      setNewRackUrl('');
      setNewOutputFormat('Markdown (.md)');
      setShowAddRackModal(false);
    } catch {
      toast('Create rack failed.', 'error');
    }
  };

  const handleCrawlRack = async (e: MouseEvent, rackId: string) => {
    e.stopPropagation();
    setCrawlingRackId(rackId);
    setCrawlNotice(null);
    try {
      const res = await fetch(`${API_BASE}/api/racks/${rackId}/crawl?max_pages=10`, {
        method: 'POST',
      });
      const data = await res.json();
      if (res.ok) {
        setCrawlNotice(
          `Indexed ${data.pages_indexed} page(s) (${data.used_mb} MB used) across W0:${data.web_dia_breakdown?.W0 ?? 0} / W1:${data.web_dia_breakdown?.W1 ?? 0} / W2:${data.web_dia_breakdown?.W2 ?? 0}`
        );
        refresh();
      } else {
        setCrawlNotice(`Crawl blocked: ${data.detail || 'Unknown error'}`);
      }
    } catch {
      setCrawlNotice('Crawl failed: Could not reach backend.');
    } finally {
      setCrawlingRackId(null);
    }
  };

  const handleRemoveRack = async (e: MouseEvent, id: string) => {
    e.stopPropagation();
    try {
      const res = await fetch(`${API_BASE}/api/racks/${id}`, { method: 'DELETE' });
      if (!res.ok) throw new Error();
      setRacks((prev) => prev.filter((r) => r.id !== id));
      setSelection((prev) => (prev ?? []).filter((item) => item !== id));
    } catch {
      toast('Delete rack failed.', 'error');
    }
  };

  const toggleRackStatus = async (e: MouseEvent, id: string) => {
    e.stopPropagation();
    try {
      const res = await fetch(`${API_BASE}/api/racks/${id}/status`, { method: 'PATCH' });
      if (!res.ok) throw new Error();
      const updated: Rack = await res.json();
      setRacks((prev) => prev.map((r) => (r.id === id ? updated : r)));
    } catch {
      toast('Toggle status failed.', 'error');
    }
  };

  return (
    <>
      {open && (
        <div className="fixed inset-0 z-40 bg-black/40 flex items-center justify-center p-4 sm:p-8 animate-in fade-in duration-300">
          <div className="w-full max-w-5xl h-full max-h-[85vh] bg-surface border border-border rounded-[2rem] shadow-2xl flex flex-col relative overflow-hidden text-foreground">
            {/* Header */}
            <div className="flex flex-wrap justify-between items-center p-4 sm:p-8 border-b border-border">
              <div className="flex items-center gap-4">
                <div className="w-12 h-12 rounded-2xl bg-accent p-[1px]">
                  <div className="w-full h-full bg-surface rounded-2xl flex items-center justify-center">
                    <LucideIcon name="Server" className="w-6 h-6 text-accent" />
                  </div>
                </div>
                <div>
                  <h2 className="text-2xl font-black text-foreground tracking-wide">Web Scraping Racks</h2>
                  <p className="text-sm text-secondary mt-1">
                    Crawl targets, export datasets, or select racks to mount into Workspace
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-4">
                <button
                  onClick={() => setShowAddRackModal(true)}
                  disabled={loadingRacks}
                  className="px-4 py-2.5 bg-accent hover:bg-accent-hover text-white dark:text-background font-bold rounded-xl text-sm flex items-center gap-2 transition-all shadow-md"
                >
                  <LucideIcon name="Plus" className="w-4 h-4" /> Create Rack
                </button>
                <button
                  aria-label="Close library"
                  onClick={onClose}
                  className="p-3 bg-surface-muted hover:bg-red-500/15 text-secondary hover:text-danger rounded-xl transition-all"
                >
                  <LucideIcon name="X" className="w-5 h-5" />
                </button>
              </div>
            </div>

            {error && <p role="alert" className="px-6 text-danger">{error}</p>}
            {crawlNotice && (
              <div className="mx-8 mt-4 px-4 py-2.5 rounded-xl bg-accent/10 border border-accent/30 text-accent text-xs font-semibold flex items-center justify-between">
                <span role="status">{crawlNotice}</span>
                <button aria-label="Dismiss notice" onClick={() => setCrawlNotice(null)} className="text-accent hover:text-foreground">
                  <LucideIcon name="X" className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            {/* Racks List Grid */}
            <div className="p-4 sm:p-8 grid grid-cols-1 md:grid-cols-2 gap-6 overflow-y-auto flex-1 content-start auto-rows-max">
              {loadingRacks && racks.length === 0 ? (
                <div className="col-span-full text-center py-12 text-secondary text-sm">
                  Loading scraping racks...
                </div>
              ) : racks.length === 0 ? (
                <div className="col-span-full text-center py-12 text-secondary text-sm">
                  No scraping racks yet. Click &ldquo;+ Create Rack&rdquo; to add your first URL target.
                </div>
              ) : (
                racks.map((rack) => {
                  const isMounted = mountedRackIds.includes(rack.id);
                  const isCrawling = crawlingRackId === rack.id;
                  return (
                    <div
                      key={rack.id}
                      onClick={() => toggleMountRack(rack.id)}
                      className={`p-4 sm:p-6 rounded-2xl border-2 transition-all flex flex-col justify-between cursor-pointer ${
                        isMounted
                          ? 'bg-surface border-accent shadow-lg shadow-accent/15'
                          : 'bg-surface border-border hover:border-accent/40 shadow-sm'
                      }`}
                    >
                      <div>
                        <div className="flex flex-wrap justify-between items-start mb-4">
                          <div className="flex items-center gap-3">
                            <div
                              className={`p-2.5 rounded-xl border ${
                                isMounted
                                  ? 'bg-accent/15 border-accent/40 text-accent'
                                  : 'bg-accent/8 border-accent/20 text-accent'
                              }`}
                            >
                              <LucideIcon name="Globe" className="w-5 h-5" />
                            </div>
                            <div>
                              <h3 className="text-lg font-bold text-foreground">{rack.name}</h3>
                              <span className="text-xs text-accent truncate block max-w-[38vw] md:max-w-40">
                                {rack.url}
                              </span>
                            </div>
                          </div>
                          <button
                            onClick={(e) => toggleRackStatus(e, rack.id)}
                            className={`px-2.5 py-1 rounded-md border text-[10px] font-bold uppercase transition-colors ${
                              rack.status === 'Active'
                                ? 'bg-emerald-600/12 text-success border-emerald-600/30'
                                : 'bg-surface-muted text-secondary border-border'
                            }`}
                          >
                            {rack.status}
                          </button>
                        </div>

                        <div className="grid grid-cols-3 gap-2 p-3 bg-surface-muted rounded-xl border border-accent/15 my-4 text-xs">
                          <div className="flex flex-col">
                            <span className="text-[10px] text-secondary uppercase">Max Data</span>
                            <span className="text-foreground font-bold">{rack.maxDataMb} MB</span>
                          </div>
                          <div className="flex flex-col">
                            <span className="text-[10px] text-secondary uppercase">Max File Size</span>
                            <span className="text-foreground font-bold">{rack.maxFileSizeMb} MB</span>
                          </div>
                          <div className="flex flex-col">
                            <span className="text-[10px] text-secondary uppercase">Pages Indexed</span>
                            <span className="text-accent font-bold">{rack.pagesIndexed ?? "—"}</span>
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap justify-between items-center pt-3 border-t border-border gap-2">
                        <button
                          aria-label={`Mount ${rack.name}`}
                          aria-pressed={isMounted}
                          onClick={(event) => {
                            event.stopPropagation();
                            toggleMountRack(rack.id);
                          }}
                          className={`inline-flex items-center gap-1.5 text-xs font-bold ${
                            isMounted ? 'text-accent' : 'text-secondary'
                          }`}
                        >
                          <LucideIcon name={isMounted ? 'CheckCircle2' : 'Circle'} className="w-4 h-4" />
                          {isMounted ? 'Mounted' : 'Click to Mount'}
                        </button>

                        <div className="flex flex-wrap items-center gap-3">
                          <button
                            onClick={(e) => handleCrawlRack(e, rack.id)}
                            disabled={isCrawling}
                            className="text-xs font-semibold text-accent hover:text-accent disabled:opacity-50"
                          >
                            {isCrawling ? 'Crawling...' : 'Crawl Now'}
                          </button>
                          <a
                            href={`${API_BASE}/api/racks/${rack.id}/export?format=jsonl`}
                            onClick={(e) => e.stopPropagation()}
                            className="text-xs text-secondary hover:text-foreground"
                          >
                            JSONL
                          </a>
                          <a
                            href={`${API_BASE}/api/racks/${rack.id}/export?format=csv`}
                            onClick={(e) => e.stopPropagation()}
                            className="text-xs text-secondary hover:text-foreground"
                          >
                            CSV
                          </a>
                          <button
                            onClick={(e) => handleRemoveRack(e, rack.id)}
                            className="text-xs text-danger hover:text-red-700 flex items-center gap-1"
                          >
                            <LucideIcon name="Trash2" className="w-3.5 h-3.5" /> Remove
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            {/* Modal Footer */}
            <div className="flex items-center justify-between px-4 sm:px-8 py-5 border-t border-border bg-surface">
              <div className="text-xs text-secondary">
                <span className="text-accent font-bold">{mountedRackIds.length}</span> rack(s) selected for Workspace retrieval
              </div>
              <button
                onClick={onClose}
                className="px-6 py-2.5 bg-accent hover:bg-accent-hover text-white dark:text-background font-black rounded-xl text-xs uppercase tracking-wider flex items-center gap-2 transition-all shadow-md"
              >
                Apply to Workspace ({mountedRackIds.length})
                <LucideIcon name="ArrowRight" className="w-4 h-4" />
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Create Scraping Rack Modal */}
      {showAddRackModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 animate-in fade-in">
          <div className="w-[500px] max-w-[94vw] max-h-[90dvh] bg-surface border border-border rounded-2xl shadow-2xl p-4 sm:p-8 relative overflow-y-auto animate-in zoom-in-95 duration-200 text-foreground">
            <div className="absolute top-0 left-0 right-0 h-1.5 bg-accent" />

            <h3 className="text-xl font-black text-foreground mb-2">Create Scraping Rack</h3>
            <p className="text-sm text-secondary mb-6">
              Configure target URL, storage caps, and output format for this scraping node.
            </p>

            <div className="space-y-4 mb-6">
              <div>
                <label htmlFor="newRackName" className="block text-xs font-semibold text-secondary uppercase mb-1">
                  Rack Name
                </label>
                <input id="newRackName"
                  type="text"
                  placeholder="e.g. FastAPI Docs"
                  value={newRackName}
                  onChange={(e) => setNewRackName(e.target.value)}
                  className="w-full bg-surface-muted border border-accent/25 rounded-xl px-4 py-2.5 text-sm text-foreground focus:outline-none focus:border-accent"
                />
              </div>

              <div>
                <label htmlFor="newRackUrl" className="block text-xs font-semibold text-secondary uppercase mb-1">
                  Target URL
                </label>
                <input id="newRackUrl"
                  type="text"
                  placeholder="https://fastapi.tiangolo.com"
                  value={newRackUrl}
                  onChange={(e) => setNewRackUrl(e.target.value)}
                  className="w-full bg-surface-muted border border-accent/25 rounded-xl px-4 py-2.5 text-sm text-foreground focus:outline-none focus:border-accent text-xs"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label htmlFor="newMaxDataSize" className="block text-[10px] font-semibold text-secondary uppercase mb-1">
                    Max Data Cap (MB)
                  </label>
                  <input id="newMaxDataSize"
                    type="text"
                    value={newMaxDataSize}
                    onChange={(e) => setNewMaxDataSize(e.target.value)}
                    className="w-full bg-surface-muted border border-accent/25 rounded-xl px-3 py-2 text-xs text-foreground focus:outline-none focus:border-accent"
                  />
                </div>
                <div>
                  <label htmlFor="newMaxFileSize" className="block text-[10px] font-semibold text-secondary uppercase mb-1">
                    Max File Size (MB)
                  </label>
                  <input id="newMaxFileSize"
                    type="text"
                    value={newMaxFileSize}
                    onChange={(e) => setNewMaxFileSize(e.target.value)}
                    className="w-full bg-surface-muted border border-accent/25 rounded-xl px-3 py-2 text-xs text-foreground focus:outline-none focus:border-accent"
                  />
                </div>
              </div>

              <div>
                <label className="block text-[10px] font-semibold text-secondary uppercase mb-2">
                  Output Format
                </label>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  {OUTPUT_FORMATS.map((fmt) => {
                    const selected = newOutputFormat === fmt.value;
                    return (
                      <button
                        type="button"
                        key={fmt.value}
                        onClick={() => setNewOutputFormat(fmt.value)}
                        className={`p-2.5 rounded-xl border text-left transition-all ${
                          selected
                            ? 'bg-accent/12 border-accent text-accent'
                            : 'bg-surface-muted border-border text-secondary hover:border-accent/40'
                        }`}
                      >
                        <div className="text-[11px] font-bold">{fmt.value}</div>
                        <div className="text-[9px] text-secondary mt-1 leading-tight">{fmt.hint}</div>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            <div className="flex gap-3">
              <button
                onClick={() => setShowAddRackModal(false)}
                className="flex-1 py-3 bg-surface-muted hover:bg-border text-foreground font-bold rounded-xl transition-colors text-sm"
              >
                Cancel
              </button>
              <button
                onClick={handleCreateRack}
                className="flex-1 py-3 bg-accent hover:bg-accent-hover text-white dark:text-background font-bold rounded-xl transition-colors shadow-md text-sm"
              >
                Deploy Rack
              </button>
            </div>
          </div>
        </div>
      )}

    </>
  );
}
