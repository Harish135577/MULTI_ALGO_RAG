'use client'
import React, { useState, useEffect, useRef } from 'react';
import { useRouter } from 'next/navigation';
import { LucideIcon } from '@/components/LucideIcon';

const API_BASE = 'http://127.0.0.1:8000';

interface ShardItem {
  id: string;
  title: string;
  category: string;
  docCount: number;
  storageSize: string;
  syncStatus: string;
  isEncrypted: boolean;
  updatedAt?: string;
}

interface ShardDocument {
  id: string;
  shardId: string;
  filename: string;
  fileType: string;
  fileSize: number;
  routingStatus: string;
  routingConfidence: number | null;
  status: string;
  createdAt: string;
}

interface AutoRouteResult {
  filename: string;
  action: string;
  shard_id?: string;
  shard_title?: string;
  confidence: number;
  chunks_stored: number;
  error?: string;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 KB';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDate(isoString: string): string {
  if (!isoString) return '—';
  // Append 'Z' if the backend timestamp has no timezone offset so JS treats it as UTC
  const hasTimezone = /[zZ]|[+-]\d{2}:?\d{2}$/.test(isoString);
  const utcString = hasTimezone ? isoString : `${isoString}Z`;
  const d = new Date(utcString);
  return d.toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: true,
  });
}

export default function LandingDashboard() {
  const router = useRouter();
  const insideFileInputRef = useRef<HTMLInputElement | null>(null);

  const [shards, setShards] = useState<ShardItem[]>([]);
  const [loadingShards, setLoadingShards] = useState(true);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [activeShards, setActiveShards] = useState<string[]>([]);

  // File Explorer State (Double-click shard)
  const [openShard, setOpenShard] = useState<ShardItem | null>(null);
  const [shardDocs, setShardDocs] = useState<ShardDocument[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [docSearchQuery, setDocSearchQuery] = useState('');
  const [isInsideUploading, setIsInsideUploading] = useState(false);
  const [copiedDoc, setCopiedDoc] = useState<ShardDocument | null>(null);
  const [isPasting, setIsPasting] = useState(false);
  const [explorerBanner, setExplorerBanner] = useState<string | null>(null);

  const [isInitializing, setIsInitializing] = useState(false);
  const [globalMenuOpen, setGlobalMenuOpen] = useState(false);
  const [shardMenuOpen, setShardMenuOpen] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');

  // Existing Shard Modals
  const [unlockPrompt, setUnlockPrompt] = useState<string | null>(null);
  const [setLockPrompt, setSetLockPrompt] = useState<string | null>(null);
  const [renamePrompt, setRenamePrompt] = useState<string | null>(null);
  const [newShardName, setNewShardName] = useState('');

  // New Shard Creation Modal
  const [addShardOpen, setAddShardOpen] = useState(false);
  const [createTitle, setCreateTitle] = useState('');
  const [createCategory, setCreateCategory] = useState('');
  const [createEncrypted, setCreateEncrypted] = useState(false);
  const [isCreatingShard, setIsCreatingShard] = useState(false);

  // AMFS Auto-Upload Modal
  const [amfsModalOpen, setAmfsModalOpen] = useState(false);
  const [amfsFiles, setAmfsFiles] = useState<File[]>([]);
  const [autoCreateShards, setAutoCreateShards] = useState(true);
  const [isAmfsUploading, setIsAmfsUploading] = useState(false);
  const [amfsResults, setAmfsResults] = useState<AutoRouteResult[]>([]);

  // Manual Upload Modal
  const [manualModalOpen, setManualModalOpen] = useState(false);
  const [manualShardId, setManualShardId] = useState('');
  const [manualFile, setManualFile] = useState<File | null>(null);
  const [isManualUploading, setIsManualUploading] = useState(false);
  const [manualStatus, setManualStatus] = useState<string | null>(null);

  const fetchShards = async () => {
    try {
      setLoadingShards(true);
      setBackendError(null);
      const res = await fetch(`${API_BASE}/api/shards`);
      if (!res.ok) throw new Error('Failed to fetch shards from FastAPI.');
      const data = await res.json();
      const list: ShardItem[] = data.shards || [];
      setShards(list);
      if (list.length > 0 && !manualShardId) {
        setManualShardId(list[0].id);
      }
      if (openShard) {
        const refreshed = list.find(s => s.id === openShard.id) || null;
        setOpenShard(refreshed);
      }
    } catch (err: any) {
      setBackendError(err.message || 'Backend unreachable on port 8000.');
    } finally {
      setLoadingShards(false);
    }
  };

  const fetchShardDocuments = async (shardId: string) => {
    try {
      setLoadingDocs(true);
      const res = await fetch(`${API_BASE}/api/shards/${shardId}/documents`);
      if (!res.ok) throw new Error('Failed to load shard documents.');
      const data = await res.json();
      setShardDocs(data.documents || []);
    } catch (err: any) {
      setExplorerBanner(`Error loading files: ${err.message}`);
    } finally {
      setLoadingDocs(false);
    }
  };

  useEffect(() => {
    fetchShards();
  }, []);

  const handleOpenShardExplorer = async (shard: ShardItem) => {
    if (shard.isEncrypted) {
      setUnlockPrompt(shard.id);
      return;
    }
    setShardMenuOpen(null);
    setDocSearchQuery('');
    setExplorerBanner(null);
    setOpenShard(shard);
    await fetchShardDocuments(shard.id);
  };

  const handleShardClick = (shard: ShardItem) => {
    if (shardMenuOpen) return;
    if (shard.isEncrypted) {
      setUnlockPrompt(shard.id);
    } else {
      toggleShard(shard.id);
    }
  };

  const toggleShard = (id: string) => {
    setActiveShards(prev => (prev.includes(id) ? prev.filter(s => s !== id) : [...prev, id]));
  };

  const handleInitialize = () => {
    setIsInitializing(true);
    setTimeout(() => {
      if (activeShards.length > 0) {
        router.push(`/workspace?shards=${activeShards.join(',')}`);
      } else {
        router.push('/workspace?mode=scraping_only');
      }
      setIsInitializing(false);
    }, 500);
  };

  const handleCreateShard = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!createTitle.trim()) return;
    setIsCreatingShard(true);
    try {
      const res = await fetch(`${API_BASE}/api/shards`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: createTitle.trim(),
          category: createCategory.trim() || 'General',
          isEncrypted: createEncrypted,
        }),
      });
      if (!res.ok) throw new Error('Failed to create shard');
      const created: ShardItem = await res.json();
      setShards(prev => [created, ...prev]);
      if (!created.isEncrypted) {
        setActiveShards(prev => [...prev, created.id]);
      }
      setCreateTitle('');
      setCreateCategory('');
      setCreateEncrypted(false);
      setAddShardOpen(false);
    } catch {
      alert('Error creating shard. Check FastAPI terminal.');
    } finally {
      setIsCreatingShard(false);
    }
  };

  const handleInsideShardFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !openShard) return;
    setIsInsideUploading(true);
    setExplorerBanner(null);
    try {
      const formData = new FormData();
      formData.append('shard_id', openShard.id);
      formData.append('file', file);

      const res = await fetch(`${API_BASE}/api/ingest/upload`, {
        method: 'POST',
        body: formData,
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Upload failed');

      setExplorerBanner(`Uploaded "${file.name}" (${data.chunks_stored} chunks indexed).`);
      await fetchShardDocuments(openShard.id);
      await fetchShards();
    } catch (err: any) {
      setExplorerBanner(`Upload failed: ${err.message}`);
    } finally {
      setIsInsideUploading(false);
      if (insideFileInputRef.current) insideFileInputRef.current.value = '';
    }
  };

  const handleDeleteDocument = async (doc: ShardDocument) => {
    if (!confirm(`Delete "${doc.filename}" and its vector chunks from this shard?`)) return;
    try {
      const res = await fetch(`${API_BASE}/api/documents/${doc.id}`, { method: 'DELETE' });
      if (!res.ok) throw new Error('Delete failed');
      if (copiedDoc?.id === doc.id) setCopiedDoc(null);
      setExplorerBanner(`Deleted "${doc.filename}".`);
      if (openShard) await fetchShardDocuments(openShard.id);
      await fetchShards();
    } catch {
      setExplorerBanner(`Error deleting "${doc.filename}".`);
    }
  };

  const handlePasteDocument = async () => {
    if (!copiedDoc || !openShard) return;
    setIsPasting(true);
    setExplorerBanner(null);
    try {
      const res = await fetch(`${API_BASE}/api/documents/${copiedDoc.id}/copy`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target_shard_id: openShard.id }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Paste failed');
      setExplorerBanner(`Pasted "${data.filename}" (${data.chunks_copied} chunks cloned).`);
      await fetchShardDocuments(openShard.id);
      await fetchShards();
    } catch (err: any) {
      setExplorerBanner(`Paste failed: ${err.message}`);
    } finally {
      setIsPasting(false);
    }
  };

  const handleAmfsUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (amfsFiles.length === 0) return;
    setIsAmfsUploading(true);
    setAmfsResults([]);
    try {
      const formData = new FormData();
      amfsFiles.forEach(file => formData.append('files', file));
      formData.append('auto_create_shards', String(autoCreateShards));

      const res = await fetch(`${API_BASE}/api/ingest/auto-upload`, {
        method: 'POST',
        body: formData,
      });
      if (!res.ok) throw new Error('AMFS auto-upload failed');
      const data = await res.json();
      setAmfsResults(data.results || []);
      await fetchShards();
    } catch {
      alert('AMFS upload failed. Check FastAPI logs.');
    } finally {
      setIsAmfsUploading(false);
    }
  };

  const handleManualUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!manualShardId || !manualFile) return;
    setIsManualUploading(true);
    setManualStatus(null);
    try {
      const formData = new FormData();
      formData.append('shard_id', manualShardId);
      formData.append('file', manualFile);

      const res = await fetch(`${API_BASE}/api/ingest/upload`, {
        method: 'POST',
        body: formData,
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Upload failed');
      setManualStatus(`Stored ${data.chunks_stored} chunks into shard successfully.`);
      setManualFile(null);
      if (openShard && openShard.id === manualShardId) {
        await fetchShardDocuments(openShard.id);
      }
      await fetchShards();
    } catch (err: any) {
      setManualStatus(`Error: ${err.message}`);
    } finally {
      setIsManualUploading(false);
    }
  };

  const applyLock = async (id: string) => {
    await fetch(`${API_BASE}/api/shards/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ isEncrypted: true }),
    });
    setActiveShards(prev => prev.filter(activeId => activeId !== id));
    if (openShard?.id === id) setOpenShard(null);
    setSetLockPrompt(null);
    await fetchShards();
  };

  const removeLock = async (id: string) => {
    await fetch(`${API_BASE}/api/shards/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ isEncrypted: false }),
    });
    setShardMenuOpen(null);
    await fetchShards();
  };

  const applyRename = async (id: string) => {
    if (newShardName.trim()) {
      await fetch(`${API_BASE}/api/shards/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: newShardName.trim() }),
      });
      await fetchShards();
    }
    setRenamePrompt(null);
    setNewShardName('');
  };

  const deleteShard = async (id: string, title?: string) => {
    if (!confirm(`Delete shard "${title || 'this shard'}" and ALL files inside it?`)) return;
    await fetch(`${API_BASE}/api/shards/${id}`, { method: 'DELETE' });
    setActiveShards(prev => prev.filter(activeId => activeId !== id));
    if (openShard?.id === id) setOpenShard(null);
    setShardMenuOpen(null);
    await fetchShards();
  };

  const filteredShards = shards.filter(
    s =>
      s.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
      s.category.toLowerCase().includes(searchQuery.toLowerCase())
  );

  const filteredDocs = shardDocs.filter(d =>
    d.filename.toLowerCase().includes(docSearchQuery.toLowerCase()) ||
    d.fileType.toLowerCase().includes(docSearchQuery.toLowerCase())
  );

  return (
    <div
      className="min-h-screen bg-[#03050a] text-slate-100 flex flex-col font-sans relative overflow-hidden"
      onClick={() => {
        setGlobalMenuOpen(false);
        setShardMenuOpen(null);
      }}
    >
      <div className="absolute top-[20%] left-[40%] w-[500px] h-[500px] bg-purple-900/10 blur-[120px] rounded-full pointer-events-none" />
      <div className="absolute bottom-[10%] right-[20%] w-[400px] h-[400px] bg-teal-900/10 blur-[100px] rounded-full pointer-events-none" />

      <header className="flex justify-between items-center px-8 py-5 border-b border-white/5 bg-[#0a0d14]/80 backdrop-blur-xl z-30">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-teal-400 to-cyan-500 flex items-center justify-center shadow-[0_0_15px_rgba(45,212,191,0.3)]">
            <LucideIcon name="Database" className="w-4 h-4 text-[#03050a]" />
          </div>
          <h1 className="text-xl font-black tracking-wide text-white flex items-center gap-1.5">
            <span className="text-slate-300">MULTI</span> ALGO RAG
          </h1>
          <span className="ml-4 px-2 py-1 bg-white/5 border border-white/10 rounded-md text-[10px] font-mono text-slate-400 uppercase tracking-widest">
            AMFS Engine
          </span>
        </div>

        <div className="flex items-center gap-4">
          <div className="relative">
            <button
              onClick={e => {
                e.stopPropagation();
                setGlobalMenuOpen(!globalMenuOpen);
                setShardMenuOpen(null);
              }}
              className="flex items-center gap-2 px-4 py-2 bg-white/5 hover:bg-white/10 border border-white/10 rounded-xl text-sm font-bold text-slate-200 transition-all"
            >
              <LucideIcon name="FolderCog" className="w-4 h-4 text-teal-400" />
              Manage Library
              <LucideIcon name="ChevronDown" className="w-3.5 h-3.5 text-slate-400" />
            </button>

            {globalMenuOpen && (
              <div
                onClick={e => e.stopPropagation()}
                className="absolute right-0 top-12 w-72 bg-[#0f131f] border border-white/10 rounded-2xl shadow-2xl p-2 z-50"
              >
                <button
                  onClick={() => {
                    setAmfsFiles([]);
                    setAmfsResults([]);
                    setAmfsModalOpen(true);
                    setGlobalMenuOpen(false);
                  }}
                  className="w-full text-left px-3.5 py-3 text-sm font-semibold text-teal-300 hover:bg-teal-500/10 rounded-xl flex items-start gap-3 transition-colors"
                >
                  <LucideIcon name="Sparkles" className="w-4 h-4 mt-0.5 text-teal-400 shrink-0" />
                  <div>
                    <div>AMFS Smart Auto-Upload</div>
                    <div className="text-[11px] font-normal text-slate-400">
                      Drop mixed files; auto-route or auto-create shards
                    </div>
                  </div>
                </button>

                <button
                  onClick={() => {
                    setManualStatus(null);
                    setManualFile(null);
                    setManualModalOpen(true);
                    setGlobalMenuOpen(false);
                  }}
                  className="w-full text-left px-3.5 py-3 text-sm font-medium text-slate-200 hover:bg-white/5 rounded-xl flex items-start gap-3 mt-1 transition-colors"
                >
                  <LucideIcon name="Upload" className="w-4 h-4 mt-0.5 text-purple-400 shrink-0" />
                  <div>
                    <div>Manual Shard Upload</div>
                    <div className="text-[11px] font-normal text-slate-400">
                      Upload directly into a chosen shard
                    </div>
                  </div>
                </button>

                <div className="h-px bg-white/10 my-1.5 mx-2" />

                <button
                  onClick={() => {
                    setActiveShards(shards.filter(s => !s.isEncrypted).map(s => s.id));
                    setGlobalMenuOpen(false);
                  }}
                  className="w-full text-left px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-white/5 rounded-xl flex items-center gap-3"
                >
                  <LucideIcon name="CheckSquare" className="w-4 h-4 text-slate-400" />
                  Select All Unlocked Shards
                </button>

                <button
                  onClick={() => {
                    fetchShards();
                    if (openShard) fetchShardDocuments(openShard.id);
                    setGlobalMenuOpen(false);
                  }}
                  className="w-full text-left px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-white/5 rounded-xl flex items-center gap-3"
                >
                  <LucideIcon name="RefreshCw" className="w-4 h-4 text-slate-400" />
                  Sync Live Shards
                </button>
              </div>
            )}
          </div>

          <button
            onClick={() => setAddShardOpen(true)}
            className="flex items-center gap-2 px-4 py-2 rounded-xl bg-teal-500/10 border border-teal-500/30 text-sm font-bold text-teal-400 hover:bg-teal-500/20 transition-all"
          >
            <LucideIcon name="Plus" className="w-4 h-4" /> Add Shard
          </button>
        </div>
      </header>

      <main className="flex-1 flex flex-col items-center justify-start p-8 z-10 w-full max-w-7xl mx-auto mt-2">
        {/* Global Clipboard Banner */}
        {copiedDoc && (
          <div className="w-full mb-4 px-4 py-2.5 rounded-xl bg-purple-500/10 border border-purple-500/30 flex justify-between items-center text-xs">
            <div className="flex items-center gap-2 text-purple-200">
              <LucideIcon name="Clipboard" className="w-4 h-4 text-purple-400" />
              <span>
                Copied to clipboard: <strong className="text-white">{copiedDoc.filename}</strong>
                {openShard ? ' — Click Paste File below to copy it into this shard.' : ' — Double-click any shard to open and paste.'}
              </span>
            </div>
            <button
              onClick={() => setCopiedDoc(null)}
              className="text-slate-400 hover:text-white px-2 py-0.5 rounded bg-white/5"
            >
              Clear
            </button>
          </div>
        )}

        {backendError && (
          <div className="w-full mb-6 p-4 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-sm flex justify-between items-center">
            <span>{backendError} (Make sure uvicorn is running on port 8000)</span>
            <button onClick={fetchShards} className="px-3 py-1 bg-rose-500/20 rounded-lg text-xs font-bold">
              Retry
            </button>
          </div>
        )}

        {/* ==================== SHARD FILE EXPLORER VIEW ==================== */}
        {openShard ? (
          <div className="w-full flex flex-col flex-1 mb-8">
            <div className="w-full flex flex-col md:flex-row justify-between md:items-center gap-4 mb-5 pb-4 border-b border-white/10">
              <div className="flex items-center gap-3">
                <button
                  onClick={() => {
                    setOpenShard(null);
                    setExplorerBanner(null);
                  }}
                  className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-xs font-bold text-slate-200 transition-colors"
                >
                  <LucideIcon name="ArrowLeft" className="w-4 h-4" /> Back to Shards
                </button>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-xl font-bold text-white">{openShard.title}</h2>
                    <span className="px-2 py-0.5 rounded bg-white/5 border border-white/10 text-[10px] text-slate-300">
                      {openShard.category}
                    </span>
                  </div>
                  <p className="text-xs text-slate-400 mt-0.5">
                    {shardDocs.length} file(s) · {openShard.storageSize} total storage
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                <div className="relative">
                  <LucideIcon name="Search" className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-2.5" />
                  <input
                    type="text"
                    placeholder="Filter files..."
                    value={docSearchQuery}
                    onChange={e => setDocSearchQuery(e.target.value)}
                    className="w-48 bg-[#0a0d14] border border-white/10 rounded-xl pl-8 pr-3 py-2 text-xs text-white focus:outline-none focus:border-teal-500"
                  />
                </div>

                {/* Hidden file input for direct manual upload inside shard */}
                <input
                  ref={insideFileInputRef}
                  type="file"
                  accept=".pdf,.docx,.xlsx,.csv,.txt,.md"
                  onChange={handleInsideShardFileUpload}
                  className="hidden"
                />
                <button
                  onClick={() => insideFileInputRef.current?.click()}
                  disabled={isInsideUploading}
                  className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-teal-500 hover:bg-teal-400 disabled:bg-slate-800 text-slate-950 font-bold text-xs transition-colors"
                >
                  <LucideIcon name="Upload" className="w-3.5 h-3.5" />
                  {isInsideUploading ? 'Uploading...' : 'Upload File'}
                </button>

                <button
                  onClick={handlePasteDocument}
                  disabled={!copiedDoc || isPasting}
                  className={`flex items-center gap-1.5 px-3.5 py-2 rounded-xl font-bold text-xs border transition-colors ${
                    copiedDoc
                      ? 'bg-purple-600 hover:bg-purple-500 border-purple-400/30 text-white'
                      : 'bg-white/5 border-white/10 text-slate-500 cursor-not-allowed'
                  }`}
                >
                  <LucideIcon name="ClipboardPaste" className="w-3.5 h-3.5" />
                  {isPasting ? 'Pasting...' : 'Paste File'}
                </button>

                <button
                  onClick={() => deleteShard(openShard.id, openShard.title)}
                  className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-rose-500/10 hover:bg-rose-500/20 border border-rose-500/30 text-rose-400 font-bold text-xs transition-colors"
                >
                  <LucideIcon name="Trash2" className="w-3.5 h-3.5" /> Delete Shard
                </button>
              </div>
            </div>

            {explorerBanner && (
              <div className="w-full mb-4 px-4 py-2.5 rounded-xl bg-teal-500/10 border border-teal-500/30 text-teal-300 text-xs flex justify-between items-center">
                <span>{explorerBanner}</span>
                <button onClick={() => setExplorerBanner(null)} className="text-teal-200 hover:text-white">
                  ✕
                </button>
              </div>
            )}

            {/* File Explorer Table */}
            <div className="w-full rounded-2xl bg-[#0a0d14] border border-white/10 overflow-hidden shadow-2xl">
              <div className="grid grid-cols-12 px-5 py-3 bg-white/[0.03] border-b border-white/10 text-[11px] font-bold uppercase tracking-wider text-slate-400">
                <div className="col-span-5">Name</div>
                <div className="col-span-3">Date Modified</div>
                <div className="col-span-1">Type</div>
                <div className="col-span-1">Size</div>
                <div className="col-span-2 text-right">Actions</div>
              </div>

              {loadingDocs ? (
                <div className="py-16 text-center text-sm text-slate-400">Loading files...</div>
              ) : filteredDocs.length === 0 ? (
                <div className="py-16 text-center">
                  <p className="text-sm text-slate-400 mb-4">This shard is empty.</p>
                  <button
                    onClick={() => insideFileInputRef.current?.click()}
                    className="px-4 py-2 rounded-xl bg-teal-500/15 border border-teal-500/30 text-teal-300 text-xs font-bold hover:bg-teal-500/25"
                  >
                    + Upload First File to {openShard.title}
                  </button>
                </div>
              ) : (
                <div className="divide-y divide-white/5">
                  {filteredDocs.map(doc => {
                    const isCopied = copiedDoc?.id === doc.id;
                    return (
                      <div
                        key={doc.id}
                        className={`grid grid-cols-12 items-center px-5 py-3.5 text-sm transition-colors ${
                          isCopied ? 'bg-purple-500/10' : 'hover:bg-white/[0.03]'
                        }`}
                      >
                        <div className="col-span-5 flex items-center gap-3 pr-3 min-w-0">
                          <div className="w-8 h-8 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center shrink-0">
                            <LucideIcon name="FileText" className="w-4 h-4 text-teal-400" />
                          </div>
                          <div className="truncate">
                            <div className="font-semibold text-white truncate">{doc.filename}</div>
                            <div className="text-[10px] text-slate-500 font-mono">{doc.routingStatus}</div>
                          </div>
                        </div>

                        <div className="col-span-3 text-xs text-slate-300 font-mono">
                          {formatDate(doc.createdAt)}
                        </div>

                        <div className="col-span-1">
                          <span className="px-2 py-0.5 rounded bg-white/5 border border-white/10 text-[10px] font-mono uppercase text-slate-300">
                            {doc.fileType || 'FILE'}
                          </span>
                        </div>

                        <div className="col-span-1 text-xs text-slate-300 font-mono">
                          {formatBytes(doc.fileSize)}
                        </div>

                        <div className="col-span-2 flex justify-end items-center gap-2">
                          <button
                            onClick={() => {
                              setCopiedDoc(doc);
                              setExplorerBanner(`Copied "${doc.filename}". You can paste it here or in another shard.`);
                            }}
                            title="Copy file"
                            className={`px-2.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1 transition-colors ${
                              isCopied
                                ? 'bg-purple-600 text-white'
                                : 'bg-white/5 hover:bg-white/10 text-slate-200 border border-white/10'
                            }`}
                          >
                            <LucideIcon name="Copy" className="w-3.5 h-3.5" />
                            {isCopied ? 'Copied' : 'Copy'}
                          </button>

                          <button
                            onClick={() => handleDeleteDocument(doc)}
                            title="Delete file"
                            className="p-1.5 rounded-lg bg-rose-500/10 hover:bg-rose-500/20 text-rose-400 border border-rose-500/20 transition-colors"
                          >
                            <LucideIcon name="Trash2" className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        ) : (
          /* ==================== SHARD GRID VIEW ==================== */
          <>
            <div className="w-full flex flex-col md:flex-row justify-between md:items-end gap-4 mb-6">
              <div>
                <h2 className="text-2xl font-bold text-slate-100 flex items-center gap-2">Data Configuration</h2>
                <p className="text-sm text-slate-400 mt-1">
                  Single-click a shard to mount it, or <span className="text-teal-400 font-medium">double-click a shard</span> to open its File Explorer.
                </p>
              </div>
              <div className="flex items-center gap-3">
                <div className="relative">
                  <LucideIcon name="Search" className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
                  <input
                    type="text"
                    placeholder="Search shards or categories..."
                    value={searchQuery}
                    onChange={e => setSearchQuery(e.target.value)}
                    className="w-64 bg-[#0a0d14] border border-white/10 rounded-xl pl-9 pr-4 py-2 text-sm text-white focus:outline-none focus:border-teal-500"
                  />
                </div>
              </div>
            </div>

            {loadingShards ? (
              <div className="w-full py-20 text-center text-slate-400 text-sm">Loading live shards from Supabase...</div>
            ) : filteredShards.length === 0 ? (
              <div className="w-full py-16 px-6 rounded-2xl bg-[#0a0d14] border border-dashed border-white/15 text-center mb-8">
                <h3 className="text-lg font-bold text-white mb-2">No Knowledge Shards Found</h3>
                <p className="text-sm text-slate-400 mb-6">
                  Create your first shard manually or drop mixed files into AMFS Auto-Upload to generate shards automatically.
                </p>
                <div className="flex justify-center gap-3">
                  <button
                    onClick={() => setAmfsModalOpen(true)}
                    className="px-4 py-2.5 rounded-xl bg-teal-500 text-slate-950 font-bold text-xs"
                  >
                    AMFS Smart Auto-Upload
                  </button>
                  <button
                    onClick={() => setAddShardOpen(true)}
                    className="px-4 py-2.5 rounded-xl bg-white/10 text-white font-bold text-xs"
                  >
                    + Create Empty Shard
                  </button>
                </div>
              </div>
            ) : (
              <div className="w-full grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-5 mb-8 z-10">
                {filteredShards.map((shard, index) => {
                  const isActive = activeShards.includes(shard.id);
                  const shortCode = `SHD-${String(index + 1).padStart(3, '0')}`;
                  return (
                    <div
                      key={shard.id}
                      onClick={() => handleShardClick(shard)}
                      onDoubleClick={e => {
                        e.stopPropagation();
                        handleOpenShardExplorer(shard);
                      }}
                      title="Single-click to select · Double-click to open files"
                      className={`relative h-60 p-5 rounded-2xl border transition-all duration-200 cursor-pointer flex flex-col justify-between group select-none ${
                        isActive
                          ? 'bg-gradient-to-br from-purple-900/20 to-[#0a0d14] border-purple-500/50 shadow-[0_0_30px_rgba(168,85,247,0.15)]'
                          : 'bg-[#0a0d14] border-white/10 hover:border-white/25'
                      }`}
                    >
                      {isActive && <div className="absolute inset-0 bg-purple-500/5 pointer-events-none rounded-2xl" />}

                      <div className="flex justify-between items-start z-20">
                        <div className="flex items-center gap-2.5">
                          <div
                            className={`w-5 h-5 rounded border flex items-center justify-center ${
                              isActive ? 'bg-purple-500 border-purple-500 text-white' : 'border-white/25 bg-transparent'
                            }`}
                          >
                            {isActive && <LucideIcon name="Check" className="w-3.5 h-3.5" />}
                          </div>
                          <span className="text-[10px] font-mono text-slate-400 uppercase">{shortCode}</span>
                          <span className="px-2 py-0.5 rounded bg-white/5 text-[10px] text-slate-300">{shard.category}</span>
                        </div>

                        <div className="flex items-center gap-1.5">
                          {shard.isEncrypted && (
                            <div className="bg-rose-500/15 border border-rose-500/30 p-1.5 rounded-lg">
                              <LucideIcon name="Lock" className="w-3.5 h-3.5 text-rose-400" />
                            </div>
                          )}
                          <div className="relative">
                            <button
                              onClick={e => {
                                e.stopPropagation();
                                setShardMenuOpen(shardMenuOpen === shard.id ? null : shard.id);
                                setGlobalMenuOpen(false);
                              }}
                              onDoubleClick={e => e.stopPropagation()}
                              aria-label="Shard options"
                              className="p-1.5 bg-white/5 hover:bg-white/15 border border-white/10 rounded-lg text-slate-200 transition-colors"
                            >
                              <LucideIcon name="MoreVertical" className="w-4 h-4" />
                            </button>
                            {shardMenuOpen === shard.id && (
                              <div
                                onClick={e => e.stopPropagation()}
                                className="absolute right-0 top-9 w-48 bg-[#0f131f] border border-white/15 rounded-xl shadow-2xl p-1.5 z-50"
                              >
                                <button
                                  onClick={() => handleOpenShardExplorer(shard)}
                                  className="w-full text-left px-3 py-2 text-xs font-semibold text-teal-300 hover:bg-teal-500/10 rounded-lg flex items-center gap-2"
                                >
                                  <LucideIcon name="FolderOpen" className="w-3.5 h-3.5" /> Open Files
                                </button>
                                <button
                                  onClick={() => {
                                    setRenamePrompt(shard.id);
                                    setNewShardName(shard.title);
                                    setShardMenuOpen(null);
                                  }}
                                  className="w-full text-left px-3 py-2 text-xs font-medium text-slate-200 hover:bg-white/5 rounded-lg flex items-center gap-2 mt-0.5"
                                >
                                  <LucideIcon name="Edit3" className="w-3.5 h-3.5" /> Rename Shard
                                </button>
                                {shard.isEncrypted ? (
                                  <button
                                    onClick={() => removeLock(shard.id)}
                                    className="w-full text-left px-3 py-2 text-xs font-medium text-teal-400 hover:bg-teal-500/10 rounded-lg flex items-center gap-2 mt-0.5"
                                  >
                                    <LucideIcon name="Unlock" className="w-3.5 h-3.5" /> Remove Lock
                                  </button>
                                ) : (
                                  <button
                                    onClick={() => {
                                      setSetLockPrompt(shard.id);
                                      setShardMenuOpen(null);
                                    }}
                                    className="w-full text-left px-3 py-2 text-xs font-medium text-amber-400 hover:bg-amber-500/10 rounded-lg flex items-center gap-2 mt-0.5"
                                  >
                                    <LucideIcon name="Lock" className="w-3.5 h-3.5" /> Lock Shard
                                  </button>
                                )}
                                <div className="h-px bg-white/10 my-1 mx-1" />
                                <button
                                  onClick={() => deleteShard(shard.id, shard.title)}
                                  className="w-full text-left px-3 py-2 text-xs font-semibold text-rose-400 hover:bg-rose-500/15 rounded-lg flex items-center gap-2"
                                >
                                  <LucideIcon name="Trash2" className="w-3.5 h-3.5" /> Delete Shard
                                </button>
                              </div>
                            )}
                          </div>
                        </div>
                      </div>

                      <div className="z-10 mt-4">
                        <h3 className="text-xl font-bold text-white mb-3 truncate">{shard.title}</h3>
                        <div className="grid grid-cols-2 gap-2 text-xs text-slate-400 mb-4">
                          <div className="flex flex-col">
                            <span className="text-[10px] uppercase tracking-wider text-slate-500">Docs</span>
                            <span className="font-mono text-slate-200">{shard.isEncrypted ? '---' : shard.docCount}</span>
                          </div>
                          <div className="flex flex-col">
                            <span className="text-[10px] uppercase tracking-wider text-slate-500">Storage</span>
                            <span className="font-mono text-slate-200">{shard.isEncrypted ? '---' : shard.storageSize}</span>
                          </div>
                        </div>
                        <div className="flex items-center justify-between border-t border-white/5 pt-3">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={`w-1.5 h-1.5 rounded-full ${
                                isActive ? 'bg-purple-400' : shard.isEncrypted ? 'bg-rose-500' : 'bg-teal-500'
                              }`}
                            />
                            <span
                              className={`text-[11px] font-semibold ${
                                isActive ? 'text-purple-300' : shard.isEncrypted ? 'text-rose-400' : 'text-teal-400'
                              }`}
                            >
                              {shard.isEncrypted ? 'Restricted' : 'Ready'}
                            </span>
                          </div>
                          <span className="text-[10px] text-slate-500 group-hover:text-teal-400 transition-colors">
                            Double-click to open
                          </span>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}

        {/* Bottom Workspace Launch Bar */}
        <div className="w-full mt-auto bg-[#0a0d14] border border-white/10 rounded-2xl p-4 flex justify-between items-center z-10 shadow-2xl">
          <div className="flex flex-col">
            <span className="text-sm font-bold text-white">Workspace Configuration</span>
            <span className="text-xs text-slate-400 mt-0.5">
              {activeShards.length === 0
                ? '0 shards selected · Proceeding will enable Web Scraping mode only'
                : `${activeShards.length} shard(s) selected for mounting`}
            </span>
          </div>
          <button
            onClick={handleInitialize}
            disabled={isInitializing}
            className={`px-6 py-3 rounded-xl font-black tracking-widest text-xs flex items-center gap-2 transition-all duration-300 ${
              isInitializing
                ? 'bg-slate-800 text-slate-400 scale-95 cursor-wait'
                : 'bg-teal-500 hover:bg-teal-400 text-slate-950 shadow-[0_0_20px_rgba(45,212,191,0.3)] hover:scale-105'
            }`}
          >
            {isInitializing ? 'MOUNTING ARCHITECTURE...' : `INITIALIZE WORKSPACE (${activeShards.length})`}
            {!isInitializing && <LucideIcon name="Zap" className="w-3.5 h-3.5" />}
          </button>
        </div>
      </main>

      {/* ADD SHARD MODAL */}
      {addShardOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md p-4">
          <form
            onSubmit={handleCreateShard}
            className="w-full max-w-md bg-[#0a0d14] border border-teal-500/30 rounded-2xl p-7 relative"
          >
            <h3 className="text-xl font-black text-white mb-1">Create Knowledge Shard</h3>
            <p className="text-xs text-slate-400 mb-6">
              AMFS automatically computes a 384-dim semantic centroid for future auto-routing.
            </p>
            <div className="space-y-4 mb-6">
              <div>
                <label className="block text-xs font-bold text-slate-300 mb-1.5">Shard Title</label>
                <input
                  type="text"
                  required
                  value={createTitle}
                  onChange={e => setCreateTitle(e.target.value)}
                  placeholder="e.g. Employee Salary, DBMS, Finance Reports"
                  className="w-full bg-white/5 border border-white/10 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-teal-500"
                />
              </div>
              <div>
                <label className="block text-xs font-bold text-slate-300 mb-1.5">Domain / Category</label>
                <input
                  type="text"
                  value={createCategory}
                  onChange={e => setCreateCategory(e.target.value)}
                  placeholder="e.g. HR, Computer Science, Legal"
                  className="w-full bg-white/5 border border-white/10 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-teal-500"
                />
              </div>
              <label className="flex items-center gap-2.5 text-xs text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={createEncrypted}
                  onChange={e => setCreateEncrypted(e.target.checked)}
                  className="rounded border-white/20 bg-white/5"
                />
                Mark as Restricted / Encrypted Vault
              </label>
            </div>
            <div className="flex gap-3">
              <button
                type="button"
                onClick={() => setAddShardOpen(false)}
                className="flex-1 py-2.5 bg-white/5 hover:bg-white/10 text-white font-bold rounded-xl text-sm"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isCreatingShard}
                className="flex-1 py-2.5 bg-teal-500 hover:bg-teal-400 text-slate-950 font-bold rounded-xl text-sm"
              >
                {isCreatingShard ? 'Creating...' : 'Create Shard'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* AMFS SMART AUTO-UPLOAD MODAL */}
      {amfsModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md p-4">
          <div className="w-full max-w-2xl bg-[#0a0d14] border border-teal-500/30 rounded-2xl p-7 relative max-h-[90vh] overflow-y-auto">
            <div className="flex justify-between items-start mb-4">
              <div>
                <span className="px-2 py-0.5 rounded bg-teal-500/10 border border-teal-500/20 text-[10px] font-mono text-teal-400 uppercase">
                  Zero-LLM Semantic Routing
                </span>
                <h3 className="text-xl font-black text-white mt-1.5">AMFS Smart Bulk Auto-Upload</h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Select multiple mixed files (PDF, DOCX, XLSX, CSV, TXT, MD). AMFS fingerprints each file and routes it automatically.
                </p>
              </div>
              <button onClick={() => setAmfsModalOpen(false)} className="text-slate-400 hover:text-white">
                <LucideIcon name="X" className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleAmfsUpload} className="space-y-4">
              <label className="block border-2 border-dashed border-white/15 hover:border-teal-500/50 rounded-2xl p-6 text-center cursor-pointer transition-colors bg-white/[0.02]">
                <input
                  type="file"
                  multiple
                  accept=".pdf,.docx,.xlsx,.csv,.txt,.md"
                  onChange={e => setAmfsFiles(Array.from(e.target.files || []))}
                  className="hidden"
                />
                <LucideIcon name="FolderUp" className="w-8 h-8 text-teal-400 mx-auto mb-2" />
                <div className="text-sm font-bold text-white">
                  {amfsFiles.length > 0
                    ? `${amfsFiles.length} file(s) selected`
                    : 'Click to select multiple files from your computer'}
                </div>
                <div className="text-xs text-slate-500 mt-1">
                  {amfsFiles.length > 0
                    ? amfsFiles.map(f => f.name).join(', ')
                    : 'No manual folder selection required'}
                </div>
              </label>

              <label className="flex items-center gap-2.5 text-xs text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={autoCreateShards}
                  onChange={e => setAutoCreateShards(e.target.checked)}
                />
                Automatically create new shards when documents introduce an unseen topic
              </label>

              <div className="flex gap-3">
                <button
                  type="button"
                  onClick={() => setAmfsModalOpen(false)}
                  className="flex-1 py-2.5 bg-white/5 hover:bg-white/10 text-white font-bold rounded-xl text-sm"
                >
                  Close
                </button>
                <button
                  type="submit"
                  disabled={isAmfsUploading || amfsFiles.length === 0}
                  className="flex-1 py-2.5 bg-teal-500 hover:bg-teal-400 disabled:bg-slate-800 disabled:text-slate-500 text-slate-950 font-bold rounded-xl text-sm"
                >
                  {isAmfsUploading ? 'Fingerprinting & Routing...' : 'Run AMFS Auto-Shard'}
                </button>
              </div>
            </form>

            {amfsResults.length > 0 && (
              <div className="mt-6 border-t border-white/10 pt-4">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-400 mb-3">
                  AMFS Routing Report
                </h4>
                <div className="space-y-2">
                  {amfsResults.map((r, idx) => (
                    <div
                      key={idx}
                      className="p-3 rounded-xl bg-white/5 border border-white/10 flex justify-between items-center text-xs"
                    >
                      <div className="truncate pr-3">
                        <div className="font-bold text-white truncate">{r.filename}</div>
                        <div className="text-slate-400 mt-0.5">
                          {r.error ? (
                            <span className="text-rose-400">{r.error}</span>
                          ) : (
                            <>
                              Shard: <span className="text-teal-300 font-semibold">{r.shard_title}</span> ·{' '}
                              {r.chunks_stored} chunks
                            </>
                          )}
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <span className="px-2 py-0.5 rounded bg-purple-500/15 text-purple-300 font-mono text-[10px]">
                          {r.action}
                        </span>
                        <span className="px-2 py-0.5 rounded bg-teal-500/15 text-teal-300 font-mono text-[10px]">
                          {(r.confidence * 100).toFixed(1)}%
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* MANUAL UPLOAD MODAL */}
      {manualModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md p-4">
          <form
            onSubmit={handleManualUpload}
            className="w-full max-w-md bg-[#0a0d14] border border-purple-500/30 rounded-2xl p-7 relative"
          >
            <h3 className="text-xl font-black text-white mb-1">Manual Shard Upload</h3>
            <p className="text-xs text-slate-400 mb-5">Directly ingest a file into a specific target shard.</p>
            <div className="space-y-4 mb-5">
              <div>
                <label className="block text-xs font-bold text-slate-300 mb-1.5">Target Shard</label>
                <select
                  value={manualShardId}
                  onChange={e => setManualShardId(e.target.value)}
                  className="w-full bg-[#0f131f] border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white focus:outline-none focus:border-purple-500"
                >
                  {shards.map(s => (
                    <option key={s.id} value={s.id}>
                      {s.title} ({s.category})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-bold text-slate-300 mb-1.5">Select File</label>
                <input
                  type="file"
                  accept=".pdf,.docx,.pptx,.xlsx,.xls,.csv,.txt,.md,.json,.yaml,.yml,.html,.htm,.xml,.tex,.rtf,.epub,.eml,.msg,.zip,.png,.jpg,.jpeg,.webp,.heic,.bmp,.tiff"
                  onChange={e => setManualFile(e.target.files?.[0] || null)}
                  className="w-full text-xs text-slate-300 file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:bg-purple-500/20 file:text-purple-300 file:font-bold"
                />
              </div>
              {manualStatus && <div className="text-xs text-teal-400 bg-teal-500/10 p-2.5 rounded-lg">{manualStatus}</div>}
            </div>
            <div className="flex gap-3">
              <button
                type="button"
                onClick={() => setManualModalOpen(false)}
                className="flex-1 py-2.5 bg-white/5 text-white font-bold rounded-xl text-sm"
              >
                Close
              </button>
              <button
                type="submit"
                disabled={isManualUploading || !manualFile}
                className="flex-1 py-2.5 bg-purple-600 hover:bg-purple-500 disabled:bg-slate-800 text-white font-bold rounded-xl text-sm"
              >
                {isManualUploading ? 'Uploading...' : 'Upload to Shard'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* UNLOCK MODAL */}
      {unlockPrompt && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md">
          <div className="w-[420px] bg-[#0a0d14] border border-rose-500/30 rounded-2xl p-8 relative">
            <h3 className="text-xl font-black text-white text-center mb-2">Vault Locked</h3>
            <p className="text-sm text-slate-400 text-center mb-8">
              The <span className="font-bold text-rose-400">{shards.find(s => s.id === unlockPrompt)?.title}</span> shard is encrypted.
            </p>
            <input
              type="password"
              placeholder="Enter decryption key..."
              className="w-full bg-white/5 border border-white/10 rounded-xl px-4 py-3 text-sm text-white focus:border-rose-500 mb-4 text-center tracking-widest font-mono"
            />
            <div className="flex gap-3">
              <button onClick={() => setUnlockPrompt(null)} className="flex-1 py-3 bg-white/5 text-white font-bold rounded-xl text-sm">
                Cancel
              </button>
              <button
                onClick={() => {
                  toggleShard(unlockPrompt);
                  setUnlockPrompt(null);
                }}
                className="flex-1 py-3 bg-rose-600 text-white font-bold rounded-xl text-sm"
              >
                Authorize
              </button>
            </div>
          </div>
        </div>
      )}

      {/* SECURE SHARD MODAL */}
      {setLockPrompt && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md">
          <div className="w-[420px] bg-[#0a0d14] border border-amber-500/30 rounded-2xl p-8 relative">
            <h3 className="text-xl font-black text-white text-center mb-2">Secure Knowledge Shard</h3>
            <p className="text-sm text-slate-400 text-center mb-6">
              Mark <span className="font-bold text-amber-400">{shards.find(s => s.id === setLockPrompt)?.title}</span> as restricted.
            </p>
            <div className="flex gap-3">
              <button onClick={() => setSetLockPrompt(null)} className="flex-1 py-3 bg-white/5 text-white font-bold rounded-xl text-sm">
                Cancel
              </button>
              <button onClick={() => applyLock(setLockPrompt)} className="flex-1 py-3 bg-amber-600 text-white font-bold rounded-xl text-sm">
                Encrypt Shard
              </button>
            </div>
          </div>
        </div>
      )}

      {/* RENAME SHARD MODAL */}
      {renamePrompt && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md">
          <div className="w-[420px] bg-[#0a0d14] border border-teal-500/30 rounded-2xl p-8 relative">
            <h3 className="text-xl font-black text-white mb-2">Rename Knowledge Shard</h3>
            <p className="text-sm text-slate-400 mb-6">Enter a new logical identifier for this data partition.</p>
            <input
              type="text"
              value={newShardName}
              onChange={e => setNewShardName(e.target.value)}
              autoFocus
              className="w-full bg-white/5 border border-white/10 rounded-xl px-4 py-3 text-sm text-white focus:outline-none focus:border-teal-500 mb-6"
            />
            <div className="flex gap-3">
              <button onClick={() => setRenamePrompt(null)} className="flex-1 py-3 bg-white/5 text-white font-bold rounded-xl text-sm">
                Cancel
              </button>
              <button onClick={() => applyRename(renamePrompt)} className="flex-1 py-3 bg-teal-600 text-white font-bold rounded-xl text-sm">
                Save Changes
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}