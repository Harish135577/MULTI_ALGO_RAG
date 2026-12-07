'use client'
import React, { useState, useEffect } from 'react';
import Link from 'next/link';
import { LucideIcon } from '@/components/LucideIcon';
import PipelineCanvas from '@/components/PipelineCanvas';
import ChatMarkdown from '@/components/ChatMarkdown';
import Gas2TraceBadge, { Gas2Trace } from '@/components/Gas2TraceBadge';
import WaterBackground from '@/components/WaterBackground';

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

  // Scraping Racks States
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
    <div className="h-screen bg-transparent text-[#0b1f3a] flex flex-col font-sans overflow-hidden relative">
      {/* Interactive Crystal Water Canvas */}
      <WaterBackground />

      <header className="flex justify-between items-center px-6 py-4 border-b border-white/60 bg-white/55 backdrop-blur-xl shadow-sm z-20">
        <div className="flex items-center gap-4">
          <Link
            href="/"
            className="p-2 bg-white/70 hover:bg-white border border-white/80 rounded-xl text-[#0b1f3a] hover:text-[#0266e8] shadow-sm transition-all"
          >
            <LucideIcon name="ArrowLeft" className="w-4 h-4" />
          </Link>
          <div>
            <h2 className="font-bold text-sm text-[#0b1f3a] tracking-wide">Workspace Phase</h2>
            <div
              className={`flex items-center gap-1.5 text-[10px] font-mono font-bold uppercase tracking-wider ${
                isOnline ? 'text-indigo-700' : 'text-[#0245a3]'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full animate-pulse ${
                  isOnline ? 'bg-indigo-600' : 'bg-[#0266e8]'
                }`}
              />
              {isOnline ? 'Cloud Network Active' : 'Local NPU Isolated'}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-4 bg-white/75 backdrop-blur-md p-1.5 rounded-2xl border border-white/90 shadow-md">
          <div className="flex items-center gap-2 px-3 border-r border-[#0b1f3a]/10">
            <LucideIcon
              name="WifiOff"
              className={`w-3.5 h-3.5 ${!isOnline ? 'text-[#0266e8]' : 'text-[#335075]/50'}`}
            />
            <button
              onClick={() => {
                setIsOnline(!isOnline);
                setSelectedModel(isOnline ? 'llama3-8b' : 'gemini-1.5-pro');
              }}
              className={`relative w-10 h-5 rounded-full transition-colors duration-300 ${
                isOnline
                  ? 'bg-indigo-500/25 border border-indigo-500/50'
                  : 'bg-[#0266e8]/20 border border-[#0266e8]/40'
              }`}
            >
              <div
                className={`absolute top-0.5 w-3.5 h-3.5 rounded-full transition-transform duration-300 ${
                  isOnline
                    ? 'translate-x-5 bg-indigo-600 shadow-sm'
                    : 'translate-x-1 bg-[#0266e8] shadow-sm'
                }`}
              />
            </button>
            <LucideIcon
              name="Wifi"
              className={`w-3.5 h-3.5 ${isOnline ? 'text-indigo-600' : 'text-[#335075]/50'}`}
            />
          </div>

          <div className="flex items-center gap-2 px-2">
            <LucideIcon
              name="Cpu"
              className={`w-4 h-4 ${isOnline ? 'text-indigo-600' : 'text-[#0266e8]'}`}
            />
            <select
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
              className="bg-transparent text-sm font-bold text-[#0b1f3a] focus:outline-none cursor-pointer appearance-none pr-4"
            >
              <optgroup label="Local (Offline)" className="bg-white text-[#0245a3]">
                <option value="llama3-8b">Llama 3.1 8B</option>
                <option value="mistral-7b">Mistral 7B</option>
              </optgroup>
              {isOnline && (
                <optgroup label="Cloud (Online)" className="bg-white text-indigo-700">
                  <option value="gemini-1.5-pro">Gemini 1.5 Pro</option>
                  <option value="gpt-4o">GPT-4o</option>
                </optgroup>
              )}
            </select>
          </div>
        </div>
      </header>

      <div className="flex flex-1 overflow-hidden z-10">
        <aside className="w-64 border-r border-white/60 bg-white/45 backdrop-blur-xl p-5 flex flex-col hidden md:flex">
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
            className="w-full py-2.5 bg-white/75 hover:bg-white border border-white/90 transition-all rounded-xl text-sm font-semibold flex items-center gap-3 text-[#0b1f3a] mb-8 shadow-sm"
          >
            <LucideIcon name="Plus" className="w-4 h-4 text-[#0266e8] ml-3" /> New Chat
          </button>

          <nav className="space-y-3">
            <button
              onClick={() => {
                fetchRacks();
                setShowScrapingLibrary(true);
              }}
              className="flex items-center justify-between text-sm font-semibold text-[#0b1f3a] hover:text-[#0245a3] transition-colors w-full px-3 py-2.5 rounded-xl bg-white/40 hover:bg-white/75 border border-white/60 shadow-sm"
            >
              <span className="flex items-center gap-3">
                <LucideIcon name="Globe" className="w-4 h-4 text-[#0266e8]" /> Scraping Library
              </span>
              {mountedRackIds.length > 0 && (
                <span className="px-2 py-0.5 rounded-full bg-[#0266e8]/15 border border-[#0266e8]/30 text-[#0245a3] text-[10px] font-mono font-bold">
                  {mountedRackIds.length}
                </span>
              )}
            </button>

            <button
              onClick={() => setShowPipeline(true)}
              className="flex items-center gap-3 text-sm font-bold text-white hover:bg-[#023e96] transition-colors w-full px-3 py-3 bg-[#0353c2] rounded-xl border border-[#0266e8] shadow-md shadow-[#0353c2]/20"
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
                  <div className="w-10 h-10 rounded-xl p-[1px] shrink-0 shadow-md bg-gradient-to-br from-[#0266e8] to-[#5da2f8]">
                    <div className="w-full h-full bg-white/90 rounded-xl flex items-center justify-center">
                      {msg.sender === 'System' ? (
                        <LucideIcon name="Terminal" className="w-5 h-5 text-[#0266e8]" />
                      ) : (
                        <LucideIcon
                          name="Bot"
                          className={`w-5 h-5 ${isOnline ? 'text-indigo-600' : 'text-[#0266e8]'}`}
                        />
                      )}
                    </div>
                  </div>
                )}

                <div className="max-w-2xl flex flex-col gap-2">
                  <div
                    className={`p-4 rounded-2xl backdrop-blur-xl border shadow-lg flex flex-col gap-3 ${
                      msg.sender === 'User'
                        ? 'rounded-tr-none bg-[#0b4ec2] text-white border-[#0266e8]/50 shadow-[#0b4ec2]/20'
                        : 'rounded-tl-none bg-white/78 text-[#0b1f3a] border-white/90 shadow-[#0b1f3a]/10'
                    }`}
                  >
                    {msg.mcpAction && (
                      <div className="flex items-center gap-2 w-fit px-3 py-1.5 rounded-lg bg-[#0266e8]/10 border border-[#0266e8]/25 text-[#0245a3] text-xs font-mono font-semibold">
                        <LucideIcon name="FileCode2" className="w-3.5 h-3.5 text-[#0266e8]" />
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
                          <p
                            className={`text-[14px] font-medium leading-relaxed tracking-wide whitespace-pre-wrap ${
                              msg.sender === 'User' ? 'text-white' : 'font-mono text-[#0b1f3a]'
                            }`}
                          >
                            {msg.text}
                          </p>
                        )}
                      </div>
                      {msg.isLocal && (
                        <div
                          title="Processed on bare metal"
                          className="mt-1 shrink-0 flex items-center justify-center w-6 h-6 bg-[#0266e8]/12 border border-[#0266e8]/25 rounded-md"
                        >
                          <LucideIcon name="Cpu" className="w-3.5 h-3.5 text-[#0266e8]" />
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div className="p-6 bg-gradient-to-t from-[#7eb2f7]/60 via-[#a7cafa]/25 to-transparent">
            {/* Mounted Scraping Racks & Shards Context Bar */}
            <div className="max-w-3xl mx-auto mb-2.5 flex flex-wrap items-center gap-2 px-1">
              <span className="text-[10px] font-mono font-bold uppercase tracking-wider text-[#0b1f3a]/70 mr-1">
                Retrieval Racks:
              </span>
              {mountedRacks.length === 0 ? (
                <span className="text-[11px] font-mono text-[#335075]">
                  None mounted (searching local shards)
                </span>
              ) : (
                mountedRacks.map((rack) => (
                  <span
                    key={rack.id}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-white/75 border border-[#0266e8]/30 text-[#0245a3] text-[11px] font-mono font-semibold shadow-sm"
                  >
                    <LucideIcon name="Globe" className="w-3 h-3 text-[#0266e8]" />
                    {rack.name}
                    <button
                      onClick={() => toggleMountRack(rack.id)}
                      title="Unmount rack"
                      className="ml-0.5 text-[#0245a3]/70 hover:text-red-600 transition-colors"
                    >
                      <LucideIcon name="X" className="w-3 h-3" />
                    </button>
                  </span>
                ))
              )}

              {mountedShardIds.map((shardId) => (
                <span
                  key={shardId}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#0353c2] border border-[#0245a3] text-white text-[11px] font-mono font-semibold shadow-sm"
                >
                  Shard: {shardId.slice(0, 8)}
                  <button
                    onClick={() => handleUnmountShard(shardId)}
                    title="Unmount shard (switch to global GAS² routing)"
                    className="ml-0.5 text-white/80 hover:text-red-200 transition-colors"
                  >
                    <LucideIcon name="X" className="w-3 h-3" />
                  </button>
                </span>
              ))}

              <button
                onClick={() => setShowScrapingLibrary(true)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/70 hover:bg-white border border-white/90 text-[#0b1f3a] text-[11px] font-mono font-semibold shadow-sm transition-colors"
              >
                <LucideIcon name="Plus" className="w-3 h-3 text-[#0266e8]" /> Select Racks
              </button>
            </div>

            <div
              className={`max-w-3xl mx-auto bg-white/80 backdrop-blur-xl rounded-2xl border p-2 flex items-center gap-2 transition-all duration-300 shadow-lg ${
                isListening
                  ? 'border-rose-500 shadow-rose-500/20'
                  : 'border-white/95 focus-within:border-[#0266e8] focus-within:ring-2 focus-within:ring-[#0266e8]/20'
              }`}
            >
              <button className="p-2.5 bg-[#0266e8]/10 hover:bg-[#0266e8]/20 rounded-xl text-[#0245a3] transition-all">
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
                    <span className="text-sm font-medium text-rose-600 font-mono animate-pulse">
                      Listening via local NLP...
                    </span>
                  </div>
                ) : (
                  <input
                    type="text"
                    value={queryInput}
                    onChange={(e) => setQueryInput(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && handleSendQuery()}
                    placeholder="Ask a question about your mounted scraping racks or shards..."
                    className="w-full bg-transparent border-0 focus:ring-0 text-sm font-medium focus:outline-none text-[#0b1f3a] placeholder-[#335075]/70 px-3"
                  />
                )}
              </div>

              <button
                onClick={() => setIsListening(!isListening)}
                className={`p-3 rounded-xl transition-all shadow-sm hover:scale-105 ${
                  isListening
                    ? 'bg-rose-500/15 text-rose-600 border border-rose-500/40'
                    : 'bg-[#0b1f3a]/5 text-[#335075] hover:bg-[#0b1f3a]/10 hover:text-[#0b1f3a]'
                }`}
              >
                <LucideIcon name={isListening ? 'MicOff' : 'Mic'} className="w-4 h-4" />
              </button>

              <button
                onClick={handleSendQuery}
                disabled={isSending}
                className={`p-3 font-black rounded-xl transition-all shadow-md hover:scale-105 disabled:opacity-50 ${
                  isOnline
                    ? 'bg-indigo-600 hover:bg-indigo-700 text-white'
                    : 'bg-[#0353c2] hover:bg-[#023e96] text-white'
                }`}
              >
                <LucideIcon name="SendHorizontal" className="w-4 h-4" />
              </button>
            </div>
          </div>
        </main>
      </div>

      {/* Dedicated Scraping Racks Library Modal */}
      {showScrapingLibrary && (
        <div className="absolute inset-0 z-40 bg-[#0b1f3a]/35 backdrop-blur-md flex items-center justify-center p-8 animate-in fade-in duration-300">
          <div className="w-full max-w-5xl h-full max-h-[85vh] bg-white/88 backdrop-blur-2xl border border-white rounded-[2rem] shadow-2xl flex flex-col relative overflow-hidden text-[#0b1f3a]">
            {/* Header */}
            <div className="flex justify-between items-center p-8 border-b border-[#0b1f3a]/10">
              <div className="flex items-center gap-4">
                <div className="w-12 h-12 rounded-2xl bg-gradient-to-br from-[#0266e8] to-[#5da2f8] p-[1px]">
                  <div className="w-full h-full bg-white rounded-2xl flex items-center justify-center">
                    <LucideIcon name="Server" className="w-6 h-6 text-[#0266e8]" />
                  </div>
                </div>
                <div>
                  <h2 className="text-2xl font-black text-[#0b1f3a] tracking-wide">Web Scraping Racks</h2>
                  <p className="text-sm text-[#335075] font-mono mt-1">
                    Crawl targets, export datasets, or select racks to mount into Workspace
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-4">
                <button
                  onClick={() => setShowAddRackModal(true)}
                  className="px-4 py-2.5 bg-[#0353c2] hover:bg-[#023e96] text-white font-bold rounded-xl text-sm flex items-center gap-2 transition-all shadow-md"
                >
                  <LucideIcon name="Plus" className="w-4 h-4" /> Create Rack
                </button>
                <button
                  onClick={() => setShowScrapingLibrary(false)}
                  className="p-3 bg-[#0b1f3a]/5 hover:bg-red-500/15 text-[#335075] hover:text-red-600 rounded-xl transition-all"
                >
                  <LucideIcon name="X" className="w-5 h-5" />
                </button>
              </div>
            </div>

            {crawlNotice && (
              <div className="mx-8 mt-4 px-4 py-2.5 rounded-xl bg-[#0266e8]/10 border border-[#0266e8]/30 text-[#0245a3] text-xs font-mono font-semibold flex items-center justify-between">
                <span>{crawlNotice}</span>
                <button onClick={() => setCrawlNotice(null)} className="text-[#0245a3] hover:text-[#0b1f3a]">
                  <LucideIcon name="X" className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            {/* Racks List Grid */}
            <div className="p-8 grid grid-cols-1 md:grid-cols-2 gap-6 overflow-y-auto flex-1 content-start auto-rows-max">
              {loadingRacks && racks.length === 0 ? (
                <div className="col-span-2 text-center py-12 text-[#335075] font-mono text-sm">
                  Loading scraping racks...
                </div>
              ) : racks.length === 0 ? (
                <div className="col-span-2 text-center py-12 text-[#335075] font-mono text-sm">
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
                      className={`p-6 rounded-2xl border-2 transition-all flex flex-col justify-between cursor-pointer ${
                        isMounted
                          ? 'bg-white border-[#0266e8] shadow-lg shadow-[#0266e8]/15'
                          : 'bg-white/65 border-white hover:border-[#0266e8]/40 shadow-sm'
                      }`}
                    >
                      <div>
                        <div className="flex justify-between items-start mb-4">
                          <div className="flex items-center gap-3">
                            <div
                              className={`p-2.5 rounded-xl border ${
                                isMounted
                                  ? 'bg-[#0266e8]/15 border-[#0266e8]/40 text-[#0245a3]'
                                  : 'bg-[#0266e8]/8 border-[#0266e8]/20 text-[#0266e8]'
                              }`}
                            >
                              <LucideIcon name="Globe" className="w-5 h-5" />
                            </div>
                            <div>
                              <h3 className="text-lg font-bold text-[#0b1f3a]">{rack.name}</h3>
                              <span className="text-xs font-mono text-[#0266e8] truncate block max-w-[240px]">
                                {rack.url}
                              </span>
                            </div>
                          </div>
                          <button
                            onClick={(e) => toggleRackStatus(e, rack.id)}
                            className={`px-2.5 py-1 rounded-md border text-[10px] font-mono font-bold uppercase transition-colors ${
                              rack.status === 'Active'
                                ? 'bg-emerald-600/12 text-emerald-800 border-emerald-600/30'
                                : 'bg-[#0b1f3a]/5 text-[#335075] border-[#0b1f3a]/15'
                            }`}
                          >
                            {rack.status}
                          </button>
                        </div>

                        <div className="grid grid-cols-3 gap-2 p-3 bg-[#e8f3ff]/80 rounded-xl border border-[#0266e8]/15 my-4 font-mono text-xs">
                          <div className="flex flex-col">
                            <span className="text-[10px] text-[#335075] uppercase">Max Data</span>
                            <span className="text-[#0b1f3a] font-bold">{rack.maxDataMb} MB</span>
                          </div>
                          <div className="flex flex-col">
                            <span className="text-[10px] text-[#335075] uppercase">Max File Size</span>
                            <span className="text-[#0b1f3a] font-bold">{rack.maxFileSizeMb} MB</span>
                          </div>
                          <div className="flex flex-col">
                            <span className="text-[10px] text-[#335075] uppercase">Pages Indexed</span>
                            <span className="text-[#0266e8] font-bold">{rack.pagesIndexed ?? 0}</span>
                          </div>
                        </div>
                      </div>

                      <div className="flex justify-between items-center pt-3 border-t border-[#0b1f3a]/10 gap-2">
                        <span
                          className={`inline-flex items-center gap-1.5 text-xs font-mono font-bold ${
                            isMounted ? 'text-[#0245a3]' : 'text-[#335075]'
                          }`}
                        >
                          <LucideIcon name={isMounted ? 'CheckCircle2' : 'Circle'} className="w-4 h-4" />
                          {isMounted ? 'Mounted' : 'Click to Mount'}
                        </span>

                        <div className="flex items-center gap-3">
                          <button
                            onClick={(e) => handleCrawlRack(e, rack.id)}
                            disabled={isCrawling}
                            className="text-xs font-mono font-semibold text-[#0266e8] hover:text-[#0245a3] disabled:opacity-50"
                          >
                            {isCrawling ? 'Crawling...' : 'Crawl Now'}
                          </button>
                          <a
                            href={`${API_BASE}/api/racks/${rack.id}/export?format=jsonl`}
                            onClick={(e) => e.stopPropagation()}
                            className="text-xs font-mono text-[#335075] hover:text-[#0b1f3a]"
                          >
                            JSONL
                          </a>
                          <a
                            href={`${API_BASE}/api/racks/${rack.id}/export?format=csv`}
                            onClick={(e) => e.stopPropagation()}
                            className="text-xs font-mono text-[#335075] hover:text-[#0b1f3a]"
                          >
                            CSV
                          </a>
                          <button
                            onClick={(e) => handleRemoveRack(e, rack.id)}
                            className="text-xs text-red-600 hover:text-red-700 flex items-center gap-1"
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
            <div className="flex items-center justify-between px-8 py-5 border-t border-[#0b1f3a]/10 bg-white/60">
              <div className="text-xs font-mono text-[#335075]">
                <span className="text-[#0266e8] font-bold">{mountedRackIds.length}</span> rack(s) selected for Workspace retrieval
              </div>
              <button
                onClick={() => setShowScrapingLibrary(false)}
                className="px-6 py-2.5 bg-[#0353c2] hover:bg-[#023e96] text-white font-black rounded-xl text-xs uppercase tracking-wider flex items-center gap-2 transition-all shadow-md"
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
        <div className="absolute inset-0 z-50 flex items-center justify-center bg-[#0b1f3a]/40 backdrop-blur-md animate-in fade-in">
          <div className="w-[500px] bg-white/95 backdrop-blur-xl border border-white rounded-2xl shadow-2xl p-8 relative overflow-hidden animate-in zoom-in-95 duration-200 text-[#0b1f3a]">
            <div className="absolute top-0 left-0 right-0 h-1.5 bg-gradient-to-r from-[#0353c2] to-[#5da2f8]" />

            <h3 className="text-xl font-black text-[#0b1f3a] mb-2">Create Scraping Rack</h3>
            <p className="text-sm text-[#335075] mb-6">
              Configure target URL, storage caps, and output format for this scraping node.
            </p>

            <div className="space-y-4 mb-6">
              <div>
                <label className="block text-xs font-mono font-semibold text-[#335075] uppercase mb-1">
                  Rack Name
                </label>
                <input
                  type="text"
                  placeholder="e.g. FastAPI Docs"
                  value={newRackName}
                  onChange={(e) => setNewRackName(e.target.value)}
                  className="w-full bg-[#e8f3ff]/60 border border-[#0266e8]/25 rounded-xl px-4 py-2.5 text-sm text-[#0b1f3a] focus:outline-none focus:border-[#0266e8]"
                />
              </div>

              <div>
                <label className="block text-xs font-mono font-semibold text-[#335075] uppercase mb-1">
                  Target URL
                </label>
                <input
                  type="text"
                  placeholder="https://fastapi.tiangolo.com"
                  value={newRackUrl}
                  onChange={(e) => setNewRackUrl(e.target.value)}
                  className="w-full bg-[#e8f3ff]/60 border border-[#0266e8]/25 rounded-xl px-4 py-2.5 text-sm text-[#0b1f3a] focus:outline-none focus:border-[#0266e8] font-mono text-xs"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[10px] font-mono font-semibold text-[#335075] uppercase mb-1">
                    Max Data Cap (MB)
                  </label>
                  <input
                    type="text"
                    value={newMaxDataSize}
                    onChange={(e) => setNewMaxDataSize(e.target.value)}
                    className="w-full bg-[#e8f3ff]/60 border border-[#0266e8]/25 rounded-xl px-3 py-2 text-xs text-[#0b1f3a] focus:outline-none focus:border-[#0266e8] font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-mono font-semibold text-[#335075] uppercase mb-1">
                    Max File Size (MB)
                  </label>
                  <input
                    type="text"
                    value={newMaxFileSize}
                    onChange={(e) => setNewMaxFileSize(e.target.value)}
                    className="w-full bg-[#e8f3ff]/60 border border-[#0266e8]/25 rounded-xl px-3 py-2 text-xs text-[#0b1f3a] focus:outline-none focus:border-[#0266e8] font-mono"
                  />
                </div>
              </div>

              <div>
                <label className="block text-[10px] font-mono font-semibold text-[#335075] uppercase mb-2">
                  Output Format
                </label>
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
                            ? 'bg-[#0266e8]/12 border-[#0266e8] text-[#0245a3]'
                            : 'bg-[#e8f3ff]/40 border-[#0b1f3a]/15 text-[#335075] hover:border-[#0266e8]/40'
                        }`}
                      >
                        <div className="text-[11px] font-mono font-bold">{fmt.value}</div>
                        <div className="text-[9px] text-[#335075] mt-1 leading-tight">{fmt.hint}</div>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            <div className="flex gap-3">
              <button
                onClick={() => setShowAddRackModal(false)}
                className="flex-1 py-3 bg-[#0b1f3a]/8 hover:bg-[#0b1f3a]/15 text-[#0b1f3a] font-bold rounded-xl transition-colors text-sm"
              >
                Cancel
              </button>
              <button
                onClick={handleCreateRack}
                className="flex-1 py-3 bg-[#0353c2] hover:bg-[#023e96] text-white font-bold rounded-xl transition-colors shadow-md text-sm"
              >
                Deploy Rack
              </button>
            </div>
          </div>
        </div>
      )}

      {showPipeline && <PipelineCanvas onClose={() => setShowPipeline(false)} />}
    </div>
  );
}