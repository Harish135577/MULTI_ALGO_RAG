'use client'
import React, { useState } from 'react';
import { LucideIcon } from '@/components/LucideIcon';
import WaterBackground from '@/components/WaterBackground';

const PHASES = [
  { id: 1, title: 'Query Transformation', algos: ['HyDE', 'Multi-Query Rewriting', 'Step-Back Prompting'], desc: 'Pre-retrieval optimization' },
  { id: 2, title: 'Intent & Metadata Routing', algos: ['Metadata Hard-Gate', 'Semantic Router'], desc: 'Domain isolation & routing' },
  { id: 3, title: 'Core Retrieval Engine', algos: ['Offline k-NN', 'Dense Vector', 'BM25', 'GraphRAG'], desc: 'Parallel search execution' },
  { id: 4, title: 'Post-Retrieval Optimization', algos: ['Cohere Rerank', 'Reciprocal Rank Fusion (RRF)'], desc: 'Context re-ordering' },
  { id: 5, title: 'Evaluation & Synthesis', algos: ['Standard Generation', 'CRAG (Corrective)', 'Self-RAG Loop'], desc: 'Agentic output generation' }
];

export default function PipelineCanvas({ onClose }: { onClose: () => void }) {
  const [preset, setPreset] = useState('Modular');
  const [activeAlgos, setActiveAlgos] = useState<Record<number, string[]>>({
    1: [], 2: ['Metadata Hard-Gate'], 3: ['Offline k-NN'], 4: [], 5: ['Standard Generation']
  });
  const [activePopover, setActivePopover] = useState<number | null>(null);

  const isPhaseActive = (phaseId: number) => {
    if (preset === 'Naïve') return phaseId === 3 || phaseId === 5;
    if (preset === 'Agentic') return phaseId === 3 || phaseId === 5;
    if (preset === 'Adaptive' || preset === 'Modular') return true;
    return true;
  };

  const toggleAlgo = (phaseId: number, algo: string) => {
    setActiveAlgos(prev => {
      const current = prev[phaseId] || [];
      if (current.includes(algo)) return { ...prev, [phaseId]: current.filter(a => a !== algo) };
      return { ...prev, [phaseId]: [...current, algo] };
    });
  };

  const activePhaseData = activePopover ? PHASES.find(p => p.id === activePopover) : null;
  const isAgenticRestricted = preset === 'Agentic' && activePopover === 5;

  return (
    <div className="absolute inset-0 z-50 flex flex-col bg-[#e8f3ff]/85 backdrop-blur-2xl text-[#0b1f3a] overflow-hidden animate-in fade-in duration-300">
      {/* Interactive Crystal Water Canvas */}
      <WaterBackground />

      <header className="relative z-20 flex justify-between items-center px-8 py-5 border-b border-white/60 bg-white/60 backdrop-blur-xl shadow-sm">
        <div className="flex items-center gap-4">
          <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-[#0353c2] to-[#5da2f8] p-[1px] shadow-md shadow-[#0353c2]/20">
            <div className="w-full h-full bg-white/95 rounded-xl flex items-center justify-center">
              <LucideIcon name="Workflow" className="w-5 h-5 text-[#0266e8]" />
            </div>
          </div>
          <div>
            <h2 className="text-xl font-black tracking-wide text-[#0b1f3a]">Pipeline Configuration</h2>
            <p className="text-xs text-[#335075] font-mono mt-0.5">Universal Master Template Engine</p>
          </div>
        </div>

        <div className="flex items-center gap-4">
          {preset === 'Modular' && (
            <span className="text-xs font-bold text-amber-800 bg-amber-100/90 px-3 py-1.5 rounded-lg border border-amber-300 shadow-sm animate-pulse">
              Manual Override Active
            </span>
          )}
          <div className="flex items-center gap-2.5 bg-white/80 p-1.5 rounded-xl border border-white/95 shadow-sm">
            <LucideIcon name="Settings2" className="w-4 h-4 text-[#335075] ml-2" />
            <select
              value={preset}
              onChange={(e) => setPreset(e.target.value)}
              className="bg-transparent text-sm font-bold text-[#0245a3] focus:outline-none cursor-pointer pr-4"
            >
              <option value="Naïve">Naïve RAG (Strict)</option>
              <option value="Agentic">Agentic RAG (Autonomous)</option>
              <option value="Adaptive">Adaptive RAG (Dynamic)</option>
              <option value="Modular">Modular (Sandbox)</option>
            </select>
          </div>
          <button
            onClick={onClose}
            className="p-2.5 bg-white/75 hover:bg-rose-50 text-[#335075] hover:text-rose-600 rounded-xl transition-all border border-white/90 hover:border-rose-200 shadow-sm"
          >
            <LucideIcon name="X" className="w-5 h-5" />
          </button>
        </div>
      </header>

      <div className="relative z-10 flex-1 overflow-y-auto p-10 flex flex-col items-center gap-4">
        {PHASES.map((phase, index) => {
          const active = isPhaseActive(phase.id);
          const selectedCount = activeAlgos[phase.id]?.length || 0;

          return (
            <React.Fragment key={phase.id}>
              <div
                onClick={() => active && setActivePopover(phase.id)}
                className={`w-full max-w-3xl rounded-2xl border backdrop-blur-xl transition-all duration-300 ease-in-out
                  ${active
                    ? 'bg-white/75 border-white/95 opacity-100 shadow-lg shadow-[#0b1f3a]/8 cursor-pointer hover:border-[#0266e8] hover:bg-white/90 hover:-translate-y-0.5'
                    : 'bg-white/35 border-white/50 opacity-45 grayscale pointer-events-none'
                  }`}
              >
                <div className="p-5 flex items-center justify-between">
                  <div className="flex items-center gap-4">
                    <div
                      className={`w-9 h-9 rounded-xl flex items-center justify-center font-black text-sm ${
                        active
                          ? 'bg-[#0266e8]/12 text-[#0245a3] border border-[#0266e8]/25'
                          : 'bg-[#0b1f3a]/10 text-[#335075]'
                      }`}
                    >
                      {phase.id}
                    </div>
                    <div>
                      <h3 className="text-lg font-bold text-[#0b1f3a]">{phase.title}</h3>
                      <p className="text-xs text-[#335075] font-mono uppercase tracking-wider">{phase.desc}</p>
                    </div>
                  </div>
                  <div className="flex items-center gap-3">
                    {active && selectedCount > 0 && (
                      <span className="text-xs font-bold text-[#0245a3] bg-[#0266e8]/12 px-2.5 py-1 rounded-md border border-[#0266e8]/25">
                        {selectedCount} Active
                      </span>
                    )}
                    {active ? (
                      <LucideIcon name="ChevronRight" className="w-5 h-5 text-[#335075]" />
                    ) : (
                      <LucideIcon name="Lock" className="w-5 h-5 text-[#335075]/60" />
                    )}
                  </div>
                </div>
              </div>

              {index < PHASES.length - 1 && (
                <div
                  className={`py-0.5 transition-opacity duration-500 ${
                    active && isPhaseActive(PHASES[index + 1].id) ? 'opacity-100' : 'opacity-25'
                  }`}
                >
                  <LucideIcon name="ArrowDown" className="w-5 h-5 text-[#0266e8]" />
                </div>
              )}
            </React.Fragment>
          );
        })}
      </div>

      {/* Algorithm Selection Popover Modal */}
      {activePopover && activePhaseData && (
        <div className="absolute inset-0 z-50 flex items-center justify-center bg-[#0b1f3a]/35 backdrop-blur-md animate-in fade-in">
          <div className="w-[450px] bg-white/95 backdrop-blur-xl border border-white rounded-2xl shadow-2xl overflow-hidden animate-in zoom-in-95 duration-200">
            <div className="flex justify-between items-center p-5 border-b border-[#0b1f3a]/10 bg-[#e8f3ff]/60">
              <div>
                <h3 className="text-lg font-black text-[#0b1f3a]">{activePhaseData.title}</h3>
                <p className="text-xs font-semibold text-[#335075] uppercase tracking-wider">Select Algorithms</p>
              </div>
              <button
                onClick={() => setActivePopover(null)}
                className="p-2 text-[#335075] hover:text-[#0b1f3a] hover:bg-white/80 rounded-lg transition-colors"
              >
                <LucideIcon name="X" className="w-5 h-5" />
              </button>
            </div>

            <div className="p-5 space-y-3">
              {activePhaseData.algos.map(algo => {
                const isSelected = activeAlgos[activePhaseData.id]?.includes(algo);
                const isLockedAlgo = isAgenticRestricted && algo === 'Standard Generation';

                return (
                  <button
                    key={algo}
                    onClick={() => toggleAlgo(activePhaseData.id, algo)}
                    disabled={isLockedAlgo}
                    className={`w-full p-4 rounded-xl text-left font-semibold transition-all flex items-center justify-between border
                      ${isLockedAlgo
                        ? 'opacity-40 bg-slate-100 border-slate-200 cursor-not-allowed text-slate-500'
                        : isSelected
                          ? 'bg-[#e8f3ff] border-[#0266e8] text-[#0245a3] shadow-sm'
                          : 'bg-white border-[#0b1f3a]/15 text-[#0b1f3a] hover:border-[#0266e8]/50 hover:bg-[#e8f3ff]/40'
                      }`}
                  >
                    <span className="flex items-center gap-3">
                      <div
                        className={`w-4 h-4 rounded-full border-2 flex items-center justify-center transition-colors ${
                          isSelected ? 'border-[#0266e8]' : 'border-[#335075]/40'
                        }`}
                      >
                        {isSelected && <div className="w-2 h-2 bg-[#0266e8] rounded-full" />}
                      </div>
                      {algo}
                    </span>
                    {isLockedAlgo && <LucideIcon name="Lock" className="w-4 h-4 text-[#335075]" />}
                  </button>
                );
              })}
            </div>

            <div className="p-5 border-t border-[#0b1f3a]/10 bg-[#e8f3ff]/40 flex justify-end">
              <button
                onClick={() => setActivePopover(null)}
                className="px-5 py-2.5 bg-[#0353c2] hover:bg-[#023e96] text-white font-bold rounded-xl transition-colors shadow-md"
              >
                Confirm Selection
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}