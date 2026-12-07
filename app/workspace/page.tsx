'use client'
import React, { useState, useEffect } from 'react';
import Link from 'next/link';
import { LucideIcon } from '@/components/LucideIcon';
import PipelineCanvas from '@/components/PipelineCanvas';
import ChatMarkdown from '@/components/ChatMarkdown';
import Gas2TraceBadge, { Gas2Trace } from '@/components/Gas2TraceBadge';

type OutputFormat = 'Markdown (.md)' | 'JSON (JSONB)' | 'CSV / JSONL';

interface ScrapingRack {
  id: string;
  name: string;
  url: string;
  maxDataMb: number;
  maxFileSizeMb: number;
  outputFormat: OutputFormat | string;
  status: string;
  pagesIndexed?: number;
  usedBytes?: number;
}

interface ChatMessage {
  sender: 'System' | 'AI' | 'User';
  text: string;
  isLocal?: boolean;
  mcpAction?: string;
  sources?: { title_or_url: string; source_type: string; score: number }[];
  gas2_trace?: Gas2Trace | null;
}

const API_BASE = 'http://127.0.0.1:8000';

const OUTPUT_FORMATS: { value: OutputFormat; hint: string }[] = [
  { value: 'Markdown (.md)', hint: 'Clean text, headings & tables for LLM context' },
  { value: 'JSON (JSONB)', hint: 'Structured metadata, provenance & JSON-LD' },
  { value: 'CSV / JSONL', hint: 'Flat rows for Excel, BI & fine-tuning exports' },
];

export default function Workspace() {
  const [isOnline, setIsOnline] = useState(false);
  const [selectedModel, setSelectedModel] = useState('llama3-8b');
  const [showPipeline, setShowPipeline] = useState(false);
  const [isListening, setIsListening] = useState(false);

  // Scraping Racks States (Backed by FastAPI + Supabase)
  const [showScrapingLibrary, setShowScrapingLibrary] = useState(false);
  const [racks, setRacks] = useState<ScrapingRack[]>([]);
  const [loadingRacks, setLoadingRacks] = useState(false);
  const [crawlingRackId, setCrawlingRackId] = useState<string | null>(null);
  const [crawlNotice, setCrawlNotice] = useState<string | null>(null);

  // Tracks which racks and shards are mounted into the active Workspace chat
  const [mountedRackIds, setMountedRackIds] = useState<string[]>([]);
  const [mountedShardIds, setMountedShardIds] = useState<string[]>([]);
  const [showAddRackModal, setShowAddRackModal] = useState(false);

  // New Rack Form State
  const [newRackName, setNewRackName] = useState('');
  const [newRackUrl, setNewRackUrl] = useState('');
  const [newMaxDataSize, setNewMaxDataSize] = useState('500');
  const [newMaxFileSize, setNewMaxFileSize] = useState('10');
  const [newOutputFormat, setNewOutputFormat] = useState<OutputFormat>('Markdown (.md)');

  // Chat State
  const [queryInput, setQueryInput] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      sender: 'System',
      text: 'System Initialized. O(1) routing active. Mount scraped racks or query local shards.',
      isLocal: true,
    },
  ]);

  const fetchRacks = async () => {
    setLoadingRacks(true);
    try {
      const res = await fetch(`${API_BASE}/api/racks`);
      if (res.ok) {
        const data: ScrapingRack[] = await res.json();
        setRacks(data);
        setMountedRackIds((prev) => {
          const valid = prev.filter((id) => data.some((r) => r.id === id));
          return valid.length > 0 ? valid : data.slice(0, 1).map((r) => r.id);
        });
      }
    } catch (err) {
      console.error('Failed to fetch racks:', err);
    } finally {
      setLoadingRacks(false);
    }
  };

  useEffect(() => {
    fetchRacks();
    const shardsParam = new URLSearchParams(window.location.search).get('shards');
    if (shardsParam) {
      setMountedShardIds(shardsParam.split(',').filter(Boolean));
    }
  }, []);

  const mountedRacks = racks.filter((r) => mountedRackIds.includes(r.id));

  const toggleMountRack = (id: string) => {
    setMountedRackIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const handleUnmountShard = (id: string) => {
    setMountedShardIds((prev) => prev.filter((item) => item !== id));
  };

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
      if (res.ok) {
        const created: ScrapingRack = await res.json();
        setRacks((prev) => [created, ...prev]);
        setMountedRackIds((prev) => [...prev, created.id]);
        setNewRackName('');
        setNewRackUrl('');
        setNewOutputFormat('Markdown (.md)');
        setShowAddRackModal(false);
      }
    } catch (err) {
      console.error('Create rack failed:', err);
    }
  };

  const handleCrawlRack = async (e: React.MouseEvent, rackId: string) => {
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
        await fetchRacks();
      } else {
        setCrawlNotice(`Crawl blocked: ${data.detail || 'Unknown error'}`);
      }
    } catch (err) {
      setCrawlNotice('Crawl failed: Could not reach backend.');
    } finally {
      setCrawlingRackId(null);
    }
  };

  const handleRemoveRack = async (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    try {
      await fetch(`${API_BASE}/api/racks/${id}`, { method: 'DELETE' });
      setRacks((prev) => prev.filter((r) => r.id !== id));
      setMountedRackIds((prev) => prev.filter((item) => item !== id));
    } catch (err) {
      console.error('Delete rack failed:', err);
    }
  };

  const toggleRackStatus = async (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    try {
      const res = await fetch(`${API_BASE}/api/racks/${id}/status`, { method: 'PATCH' });
      if (res.ok) {
        const updated: ScrapingRack = await res.json();
        setRacks((prev) => prev.map((r) => (r.id === id ? updated : r)));
      }
    } catch (err) {
      console.error('Toggle status failed:', err);
    }
  };

  const handleSendQuery = async () => {
    const trimmed = queryInput.trim();
    if (!trimmed || isSending) return;

    setMessages((prev) => [...prev, { sender: 'User', text: trimmed }]);
    setQueryInput('');
    setIsSending(true);

    try {
      const res = await fetch(`${API_BASE}/api/chat/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          query: trimmed,
          rack_ids: mountedRackIds,
          shard_ids: mountedShardIds,
          model: selectedModel,
          online: isOnline,
          top_k: 5,
        }),
      });
      const data = await res.json();
      if (res.ok) {
        const topSrc = data.sources?.[0]?.title_or_url;
        setMessages((prev) => [
          ...prev,
          {
            sender: 'AI',
            mcpAction: topSrc ? `${topSrc} (${data.chunks_used ?? 0} chunks)` : undefined,
            text: data.answer || 'No matching context found.',
            sources: data.sources || [],
            gas2_trace: data.gas2_trace ?? null,
          },
        ]);
      } else {
        setMessages((prev) => [
          ...prev,
          { sender: 'AI', text: `Retrieval error: ${data.detail || 'Request failed'}` },
        ]);
      }
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { sender: 'AI', text: 'Could not reach backend retrieval engine on port 8000.' },
      ]);
    } finally {
      setIsSending(false);
    }
  };

  return (
    <div className="h-screen bg-[#03050a] text-slate-100 flex flex-col font-sans overflow-hidden relative">
      <div className="absolute inset-0 bg-[linear-gradient(to_right,#80808012_1px,transparent_1px),linear-gradient(to_bottom,#80808012_1px,transparent_1px)] bg-[size:24px_24px] -z-10" />
      <div className={`absolute top-0 left-0 right-0 h-96 bg-gradient-to-b ${isOnline ? 'from-purple-900/20' : 'from-teal-900/20'} to-transparent -z-10 blur-3xl transition-colors duration-1000`} />

      <header className="flex justify-between items-center px-6 py-4 border-b border-white/10 bg-[#03050a]/80 backdrop-blur-xl z-20">
        <div className="flex items-center gap-4">
          <Link href="/" className="p-2 bg-white/5 hover:bg-white/10 border border-white/10 rounded-xl text-slate-300 hover:text-white transition-all">
            <LucideIcon name="ArrowLeft" className="w-4 h-4" />
          </Link>
          <div>
            <h2 className="font-bold text-sm text-slate-100 tracking-wide">Workspace Phase</h2>
            <div className={`flex items-center gap-1.5 text-[10px] font-mono font-bold uppercase tracking-wider ${isOnline ? 'text-purple-400' : 'text-teal-400'}`}>
              <span className={`w-1.5 h-1.5 rounded-full animate-pulse ${isOnline ? 'bg-purple-400' : 'bg-teal-400'}`} />
              {isOnline ? 'Cloud Network Active' : 'Local NPU Isolated'}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-4 bg-[#0a0d14] p-1.5 rounded-2xl border border-white/10 shadow-lg">
          <div className="flex items-center gap-2 px-3 border-r border-white/10">
            <LucideIcon name="WifiOff" className={`w-3.5 h-3.5 ${!isOnline ? 'text-teal-400' : 'text-slate-600'}`} />
            <button
              onClick={() => {
                setIsOnline(!isOnline);
                setSelectedModel(isOnline ? 'llama3-8b' : 'gemini-1.5-pro');
              }}
              className={`relative w-10 h-5 rounded-full transition-colors duration-300 ${isOnline ? 'bg-purple-500/30 border border-purple-500/50' : 'bg-teal-500/30 border border-teal-500/50'}`}
            >
              <div className={`absolute top-0.5 w-3.5 h-3.5 rounded-full transition-transform duration-300 ${isOnline ? 'translate-x-5 bg-purple-400 shadow-[0_0_10px_#c084fc]' : 'translate-x-1 bg-teal-400 shadow-[0_0_10px_#2dd4bf]'}`} />
            </button>
            <LucideIcon name="Wifi" className={`w-3.5 h-3.5 ${isOnline ? 'text-purple-400' : 'text-slate-600'}`} />
          </div>

          <div className="flex items-center gap-2 px-2">
            <LucideIcon name="Cpu" className={`w-4 h-4 ${isOnline ? 'text-purple-400' : 'text-teal-400'}`} />
            <select
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
              className="bg-transparent text-sm font-bold text-slate-200 focus:outline-none cursor-pointer appearance-none pr-4"
            >
              <optgroup label="Local (Offline)" className="bg-[#0a0d14] text-teal-400">
                <option value="llama3-8b">Llama 3.1 8B</option>
                <option value="mistral-7b">Mistral 7B</option>
              </optgroup>
              {isOnline && (
                <optgroup label="Cloud (Online)" className="bg-[#0a0d14] text-purple-400">
                  <option value="gemini-1.5-pro">Gemini 1.5 Pro</option>
                  <option value="gpt-4o">GPT-4o</option>
                </optgroup>
              )}
            </select>
          </div>
        </div>
      </header>

      <div className="flex flex-1 overflow-hidden z-10">
        <aside className="w-64 border-r border-white/5 bg-[#0a0d14]/60 backdrop-blur-md p-5 flex flex-col hidden md:flex">
          <button
            onClick={() =>
              setMessages([
                {
                  sender: 'System',
                  text: 'New session started. Select mounted racks or ask anything from indexed sources.',
                  isLocal: true,
                },
              ])
            }
            className="w-full py-2.5 bg-white/5 hover:bg-white/10 border border-white/10 transition-all rounded-xl text-sm font-semibold flex items-center gap-3 text-slate-200 mb-8 shadow-sm"
          >
            <LucideIcon name="Plus" className="w-4 h-4 text-teal-400 ml-3" /> New Chat
          </button>

          <nav className="space-y-4">
            <button
              onClick={() => {
                fetchRacks();
                setShowScrapingLibrary(true);
              }}
              className="flex items-center justify-between text-sm font-medium text-slate-300 hover:text-white transition-colors w-full px-3 py-2.5 rounded-xl hover:bg-white/5 border border-transparent hover:border-white/10"
            >
              <span className="flex items-center gap-3">
                <LucideIcon name="Globe" className="w-4 h-4 text-teal-400" /> Scraping Library
              </span>
              {mountedRackIds.length > 0 && (
                <span className="px-2 py-0.5 rounded-full bg-teal-500/20 border border-teal-500/30 text-teal-300 text-[10px] font-mono font-bold">
                  {mountedRackIds.length}
                </span>
              )}
            </button>

            <button
              onClick={() => setShowPipeline(true)}
              className="flex items-center gap-3 text-sm font-bold text-teal-400 hover:text-teal-300 transition-colors w-full px-3 py-3 bg-teal-500/10 rounded-xl border border-teal-500/20 shadow-[inset_0_0_15px_rgba(45,212,191,0.05)]"
            >
              <LucideIcon name="Workflow" className="w-4 h-4" /> Pipeline Config
            </button>
          </nav>
        </aside>

        <main className="flex-1 flex flex-col bg-transparent relative">
          <div className="flex-1 overflow-y-auto p-6 md:p-10 space-y-6">
            {messages.map((msg, idx) => (
              <div key={idx} className={`flex gap-4 ${msg.sender === 'User' ? 'justify-end' : ''}`}>
                {msg.sender !== 'User' && (
                  <div className={`w-10 h-10 rounded-xl p-[1px] shrink-0 shadow-lg ${isOnline && msg.sender !== 'System' ? 'bg-gradient-to-br from-purple-500 to-indigo-600 shadow-purple-500/20' : 'bg-gradient-to-br from-teal-500 to-indigo-600 shadow-teal-500/20'}`}>
                    <div className="w-full h-full bg-[#0a0d14] rounded-xl flex items-center justify-center">
                      {msg.sender === 'System' ? (
                        <LucideIcon name="Terminal" className="w-5 h-5 text-teal-400" />
                      ) : (
                        <LucideIcon name="Bot" className={`w-5 h-5 ${isOnline ? 'text-purple-400' : 'text-teal-400'}`} />
                      )}
                    </div>
                  </div>
                )}

                <div className="max-w-2xl flex flex-col gap-2">
                  <div className={`p-4 rounded-2xl backdrop-blur-md text-slate-200 border shadow-xl flex flex-col gap-3 ${
                    msg.sender === 'User'
                      ? 'rounded-tr-none bg-teal-500/15 border-teal-500/30'
                      : 'rounded-tl-none bg-[#0a0d14]/90 border-white/10'
                  }`}>
                    {msg.mcpAction && (
                      <div className="flex items-center gap-2 w-fit px-3 py-1.5 rounded-lg bg-amber-500/10 border border-amber-500/20 text-amber-200/90 text-xs font-mono">
                        <LucideIcon name="FileCode2" className="w-3.5 h-3.5 text-amber-400" />
                        Source: {msg.mcpAction}
                      </div>
                    )}
                    <div className="flex items-start justify-between gap-4">
                      <div className="flex-1 min-w-0">
                        {msg.sender === 'AI' ? (
                          <>
                            <ChatMarkdown content={msg.text} />
                            <Gas2TraceBadge trace={msg.gas2_trace} />
                          </>
                        ) : (
                          <p className="text-[14px] font-medium leading-relaxed tracking-wide font-mono text-teal-50/90 whitespace-pre-wrap">
                            {msg.text}
                          </p>
                        )}
                      </div>
                      {msg.isLocal && (
                        <div title="Processed on bare metal" className="mt-1 shrink-0 flex items-center justify-center w-6 h-6 bg-teal-500/10 border border-teal-500/20 rounded-md">
                          <LucideIcon name="Cpu" className="w-3.5 h-3.5 text-teal-400" />
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div className="p-6 bg-gradient-to-t from-[#03050a] to-transparent">
            {/* Mounted Scraping Racks & Shards Context Bar */}
            <div className="max-w-3xl mx-auto mb-2.5 flex flex-wrap items-center gap-2 px-1">
              <span className="text-[10px] font-mono uppercase tracking-wider text-slate-500 mr-1">
                Retrieval Racks:
              </span>
              {mountedRacks.length === 0 ? (
                <span className="text-[11px] font-mono text-slate-500">
                  None mounted (searching local shards)
                </span>
              ) : (
                mountedRacks.map((rack) => (
                  <span
                    key={rack.id}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-teal-500/10 border border-teal-500/30 text-teal-300 text-[11px] font-mono"
                  >
                    <LucideIcon name="Globe" className="w-3 h-3 text-teal-400" />
                    {rack.name}
                    <button
                      onClick={() => toggleMountRack(rack.id)}
                      title="Unmount rack"
                      className="ml-0.5 text-teal-400/70 hover:text-red-400 transition-colors"
                    >
                      <LucideIcon name="X" className="w-3 h-3" />
                    </button>
                  </span>
                ))
              )}

              {mountedShardIds.map((shardId) => (
                <span
                  key={shardId}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-indigo-500/15 border border-indigo-400/30 text-indigo-200 text-[11px] font-mono"
                >
                  Shard: {shardId.slice(0, 8)}
                  <button
                    onClick={() => handleUnmountShard(shardId)}
                    title="Unmount shard (switch to global GAS² routing)"
                    className="ml-0.5 text-indigo-300/70 hover:text-red-400 transition-colors"
                  >
                    <LucideIcon name="X" className="w-3 h-3" />
                  </button>
                </span>
              ))}

              <button
                onClick={() => setShowScrapingLibrary(true)}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-slate-300 text-[11px] font-mono transition-colors"
              >
                <LucideIcon name="Plus" className="w-3 h-3 text-teal-400" /> Select Racks
              </button>
            </div>

            <div className={`max-w-3xl mx-auto bg-[#0a0d14]/90 backdrop-blur-xl rounded-2xl border p-2 flex items-center gap-2 transition-all duration-300 ${isListening ? 'border-rose-500/50 shadow-[0_0_30px_rgba(244,63,94,0.2)]' : 'border-white/10 shadow-[0_0_30px_rgba(0,0,0,0.5)] focus-within:border-teal-500/50'}`}>
              <button className="p-2.5 bg-white/5 hover:bg-white/10 rounded-xl text-slate-300 transition-all">
                <LucideIcon name="Plus" className="w-5 h-5" />
              </button>

              <div className="flex-1 relative flex items-center">
                {isListening ? (
                  <div className="w-full flex items-center gap-3 px-3">
                    <div className="flex gap-1">
                      <span className="w-1 h-3 bg-rose-500 rounded-sm animate-pulse" style={{ animationDelay: '0ms' }} />
                      <span className="w-1 h-5 bg-rose-500 rounded-sm animate-pulse" style={{ animationDelay: '150ms' }} />
                      <span className="w-1 h-3 bg-rose-500 rounded-sm animate-pulse" style={{ animationDelay: '300ms' }} />
                    </div>
                    <span className="text-sm font-medium text-rose-400 font-mono animate-pulse">Listening via local NLP...</span>
                  </div>
                ) : (
                  <input
                    type="text"
                    value={queryInput}
                    onChange={(e) => setQueryInput(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && handleSendQuery()}
                    placeholder="Ask a question about your mounted scraping racks or shards..."
                    className="w-full bg-transparent border-0 focus:ring-0 text-sm font-medium focus:outline-none text-white placeholder-slate-500 px-3"
                  />
                )}
              </div>

              <button onClick={() => setIsListening(!isListening)} className={`p-3 rounded-xl transition-all shadow-lg hover:scale-105 ${isListening ? 'bg-rose-500/20 text-rose-400 border border-rose-500/50 shadow-rose-500/30' : 'bg-white/5 text-slate-400 hover:bg-white/10 hover:text-white border border-transparent'}`}>
                <LucideIcon name={isListening ? 'MicOff' : 'Mic'} className="w-4 h-4" />
              </button>

              <button
                onClick={handleSendQuery}
                disabled={isSending}
                className={`p-3 font-black rounded-xl transition-all shadow-lg hover:scale-105 disabled:opacity-50 ${isOnline ? 'bg-purple-500 hover:bg-purple-400 text-white' : 'bg-teal-500 hover:bg-teal-400 text-slate-950'}`}
              >
                <LucideIcon name="SendHorizontal" className="w-4 h-4" />
              </button>
            </div>
          </div>
        </main>
      </div>

      {/* Dedicated Scraping Racks Library Modal */}
      {showScrapingLibrary && (
        <div className="absolute inset-0 z-40 bg-[#03050a]/95 backdrop-blur-2xl flex items-center justify-center p-8 animate-in fade-in duration-300">
          <div className="w-full max-w-5xl h-full max-h-[85vh] bg-[#0a0d14] border border-white/10 rounded-[2rem] shadow-2xl flex flex-col relative overflow-hidden">

            {/* Header */}
            <div className="flex justify-between items-center p-8 border-b border-white/5">
              <div className="flex items-center gap-4">
                <div className="w-12 h-12 rounded-2xl bg-gradient-to-br from-teal-400 to-cyan-500 p-[1px]">
                  <div className="w-full h-full bg-[#0a0d14] rounded-2xl flex items-center justify-center">
                    <LucideIcon name="Server" className="w-6 h-6 text-teal-400" />
                  </div>
                </div>
                <div>
                  <h2 className="text-2xl font-black text-white tracking-wide">Web Scraping Racks</h2>
                  <p className="text-sm text-slate-400 font-mono mt-1">Crawl targets, export datasets, or select racks to mount into Workspace</p>
                </div>
              </div>

              <div className="flex items-center gap-4">
                <button
                  onClick={() => setShowAddRackModal(true)}
                  className="px-4 py-2.5 bg-teal-500 hover:bg-teal-400 text-slate-950 font-bold rounded-xl text-sm flex items-center gap-2 transition-all shadow-lg shadow-teal-500/20"
                >
                  <LucideIcon name="Plus" className="w-4 h-4" /> Create Rack
                </button>
                <button onClick={() => setShowScrapingLibrary(false)} className="p-3 bg-white/5 hover:bg-red-500/20 text-slate-400 hover:text-red-400 rounded-xl transition-all border border-transparent hover:border-red-500/30">
                  <LucideIcon name="X" className="w-5 h-5" />
                </button>
              </div>
            </div>

            {crawlNotice && (
              <div className="mx-8 mt-4 px-4 py-2.5 rounded-xl bg-teal-500/10 border border-teal-500/30 text-teal-300 text-xs font-mono flex items-center justify-between">
                <span>{crawlNotice}</span>
                <button onClick={() => setCrawlNotice(null)} className="text-teal-400 hover:text-white">
                  <LucideIcon name="X" className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            {/* Racks List Grid (Fixed height & smooth top-to-bottom scroll) */}
            <div className="p-8 grid grid-cols-1 md:grid-cols-2 gap-6 overflow-y-auto flex-1 content-start auto-rows-max">
              {loadingRacks && racks.length === 0 ? (
                <div className="col-span-2 text-center py-12 text-slate-400 font-mono text-sm">
                  Loading scraping racks from Supabase...
                </div>
              ) : racks.length === 0 ? (
                <div className="col-span-2 text-center py-12 text-slate-400 font-mono text-sm">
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
                      className={`p-6 rounded-2xl border transition-all flex flex-col justify-between cursor-pointer ${
                        isMounted
                          ? 'bg-teal-500/[0.06] border-teal-400/60 shadow-[0_0_25px_rgba(45,212,191,0.12)]'
                          : 'bg-white/[0.02] border-white/10 hover:border-white/25'
                      }`}
                    >
                      <div>
                        <div className="flex justify-between items-start mb-4">
                          <div className="flex items-center gap-3">
                            <div className={`p-2.5 rounded-xl border ${isMounted ? 'bg-teal-500/20 border-teal-400/40 text-teal-300' : 'bg-teal-500/10 border-teal-500/20 text-teal-400'}`}>
                              <LucideIcon name="Globe" className="w-5 h-5" />
                            </div>
                            <div>
                              <h3 className="text-lg font-bold text-white">{rack.name}</h3>
                              <span className="text-xs font-mono text-teal-400 truncate block max-w-[240px]">{rack.url}</span>
                            </div>
                          </div>
                          <button
                            onClick={(e) => toggleRackStatus(e, rack.id)}
                            className={`px-2.5 py-1 rounded-md border text-[10px] font-mono font-bold uppercase transition-colors ${
                              rack.status === 'Active'
                                ? 'bg-teal-500/10 text-teal-400 border-teal-500/20 hover:bg-teal-500/20'
                                : 'bg-white/5 text-slate-400 border-white/10 hover:text-slate-200'
                            }`}
                          >
                            {rack.status}
                          </button>
                        </div>

                        {/* Rack Constraints & Output Format Display */}
                        <div className="grid grid-cols-3 gap-2 p-3 bg-black/40 rounded-xl border border-white/5 my-4 font-mono text-xs">
                          <div className="flex flex-col">
                            <span className="text-[10px] text-slate-500 uppercase">Max Data</span>
                            <span className="text-slate-200 font-bold">{rack.maxDataMb} MB</span>
                          </div>
                          <div className="flex flex-col">
                            <span className="text-[10px] text-slate-500 uppercase">Max File Size</span>
                            <span className="text-slate-200 font-bold">{rack.maxFileSizeMb} MB</span>
                          </div>
                          <div className="flex flex-col">
                            <span className="text-[10px] text-slate-500 uppercase">Pages Indexed</span>
                            <span className="text-teal-400 font-bold">{rack.pagesIndexed ?? 0}</span>
                          </div>
                        </div>
                      </div>

                      <div className="flex justify-between items-center pt-3 border-t border-white/5 gap-2">
                        <span className={`inline-flex items-center gap-1.5 text-xs font-mono font-bold ${isMounted ? 'text-teal-300' : 'text-slate-500'}`}>
                          <LucideIcon name={isMounted ? 'CheckCircle2' : 'Circle'} className="w-4 h-4" />
                          {isMounted ? 'Mounted' : 'Click to Mount'}
                        </span>

                        <div className="flex items-center gap-3">
                          <button
                            onClick={(e) => handleCrawlRack(e, rack.id)}
                            disabled={isCrawling}
                            className="text-xs font-mono text-teal-300 hover:text-teal-200 disabled:opacity-50"
                          >
                            {isCrawling ? 'Crawling...' : 'Crawl Now'}
                          </button>
                          <a
                            href={`${API_BASE}/api/racks/${rack.id}/export?format=jsonl`}
                            onClick={(e) => e.stopPropagation()}
                            className="text-xs font-mono text-slate-300 hover:text-white"
                          >
                            JSONL
                          </a>
                          <a
                            href={`${API_BASE}/api/racks/${rack.id}/export?format=csv`}
                            onClick={(e) => e.stopPropagation()}
                            className="text-xs font-mono text-slate-300 hover:text-white"
                          >
                            CSV
                          </a>
                          <button
                            onClick={(e) => handleRemoveRack(e, rack.id)}
                            className="text-xs text-red-400 hover:text-red-300 flex items-center gap-1"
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

            {/* Modal Footer: Apply & Return to Workspace */}
            <div className="flex items-center justify-between px-8 py-5 border-t border-white/10 bg-black/40">
              <div className="text-xs font-mono text-slate-400">
                <span className="text-teal-400 font-bold">{mountedRackIds.length}</span> rack(s) selected for Workspace retrieval
              </div>
              <button
                onClick={() => setShowScrapingLibrary(false)}
                className="px-6 py-2.5 bg-teal-500 hover:bg-teal-400 text-slate-950 font-black rounded-xl text-xs uppercase tracking-wider flex items-center gap-2 transition-all shadow-lg shadow-teal-500/20"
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
        <div className="absolute inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md animate-in fade-in">
          <div className="w-[500px] bg-[#0a0d14] border border-teal-500/30 rounded-2xl shadow-[0_0_50px_rgba(45,212,191,0.15)] p-8 relative overflow-hidden animate-in zoom-in-95 duration-200">
            <div className="absolute top-0 left-0 right-0 h-1 bg-gradient-to-r from-teal-400 to-cyan-500" />

            <h3 className="text-xl font-black text-white mb-2">Create Scraping Rack</h3>
            <p className="text-sm text-slate-400 mb-6">Configure target URL, storage caps, and output format for this scraping node.</p>

            <div className="space-y-4 mb-6">
              <div>
                <label className="block text-xs font-mono text-slate-400 uppercase mb-1">Rack Name</label>
                <input type="text" placeholder="e.g. FastAPI Docs" value={newRackName} onChange={(e) => setNewRackName(e.target.value)} className="w-full bg-white/5 border border-white/10 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-teal-500" />
              </div>

              <div>
                <label className="block text-xs font-mono text-slate-400 uppercase mb-1">Target URL</label>
                <input type="text" placeholder="https://fastapi.tiangolo.com" value={newRackUrl} onChange={(e) => setNewRackUrl(e.target.value)} className="w-full bg-white/5 border border-white/10 rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none focus:border-teal-500 font-mono text-xs" />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[10px] font-mono text-slate-400 uppercase mb-1">Max Data Cap (MB)</label>
                  <input type="text" value={newMaxDataSize} onChange={(e) => setNewMaxDataSize(e.target.value)} className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-teal-500 font-mono" />
                </div>
                <div>
                  <label className="block text-[10px] font-mono text-slate-400 uppercase mb-1">Max File Size (MB)</label>
                  <input type="text" value={newMaxFileSize} onChange={(e) => setNewMaxFileSize(e.target.value)} className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-teal-500 font-mono" />
                </div>
              </div>

              <div>
                <label className="block text-[10px] font-mono text-slate-400 uppercase mb-2">Output Format</label>
                <div className="grid grid-cols-3 gap-2">
                  {OUTPUT_FORMATS.map((fmt) => {
                    const selected = newOutputFormat === fmt.value;
                    return (
                      <button
                        type="button"
                        key={fmt.value}
                        onClick={() => setNewOutputFormat(fmt.value)}
                        className={`p-2.5 rounded-xl border text-left transition-all ${
                          selected
                            ? 'bg-teal-500/15 border-teal-400 text-teal-300'
                            : 'bg-white/5 border-white/10 text-slate-400 hover:border-white/20'
                        }`}
                      >
                        <div className="text-[11px] font-mono font-bold">{fmt.value}</div>
                        <div className="text-[9px] text-slate-400 mt-1 leading-tight">{fmt.hint}</div>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            <div className="flex gap-3">
              <button onClick={() => setShowAddRackModal(false)} className="flex-1 py-3 bg-white/5 hover:bg-white/10 text-white font-bold rounded-xl transition-colors text-sm">Cancel</button>
              <button onClick={handleCreateRack} className="flex-1 py-3 bg-teal-600 hover:bg-teal-500 text-slate-950 font-bold rounded-xl transition-colors shadow-lg shadow-teal-600/20 text-sm">Deploy Rack</button>
            </div>
          </div>
        </div>
      )}

      {showPipeline && <PipelineCanvas onClose={() => setShowPipeline(false)} />}
    </div>
  );
}