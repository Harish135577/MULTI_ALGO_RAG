'use client';

import React from 'react';

export interface Stage1Shard {
  shard_id: string;
  title: string;
  category?: string;
  similarity: number;
}

export interface Stage2Neighbor {
  shard_id: string;
  title: string;
  via_shard_id?: string;
  relation_type: string;
  weight: number;
  shared_entities?: string;
}

export interface Gas2Trace {
  mode: string;
  mounted_shard_ids?: string[];
  mounted_rack_ids?: string[];
  stage1_routed_shards?: Stage1Shard[];
  stage2_graph_neighbors?: Stage2Neighbor[];
  total_shards?: number;
  shards_searched?: number;
  search_space_reduction_pct?: number;
}

interface Gas2TraceBadgeProps {
  trace?: Gas2Trace | null;
}

export default function Gas2TraceBadge({ trace }: Gas2TraceBadgeProps) {
  if (!trace) {
    return null;
  }

  const modeLabels: Record<string, string> = {
    GAS2_THREE_STAGE: 'GAS² 3-STAGE AUTO-ROUTE',
    MOUNTED_SHARDS: 'LOCKED SHARD ISOLATION',
    SCRAPING_RACKS: 'SCRAPING RACK SEARCH',
    MOUNTED_SHARDS_AND_RACKS: 'HYBRID SHARD + RACK',
  };

  const label = modeLabels[trace.mode] || trace.mode;
  const stage1 = trace.stage1_routed_shards || [];
  const stage2 = trace.stage2_graph_neighbors || [];

  return (
    <div className="mt-3 rounded-lg border border-teal-500/20 bg-zinc-950/70 px-3 py-2 font-mono text-[11px] text-zinc-300">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-teal-500/15 px-2 py-0.5 text-teal-300 border border-teal-500/30">
          {label}
        </span>

        {trace.mode === 'GAS2_THREE_STAGE' && (
          <>
            <span className="text-zinc-400">
              Searched{' '}
              <span className="text-zinc-100">
                {trace.shards_searched ?? 0}/{trace.total_shards ?? 0}
              </span>{' '}
              shards
            </span>
            <span className="rounded bg-emerald-500/15 px-2 py-0.5 text-emerald-300 border border-emerald-500/30">
              {trace.search_space_reduction_pct ?? 0}% Space Skipped
            </span>
          </>
        )}

        {trace.mode === 'MOUNTED_SHARDS' && (
          <span className="text-zinc-400">
            Strict isolation:{' '}
            <span className="text-zinc-100">
              {trace.shards_searched ?? trace.mounted_shard_ids?.length ?? 1}
            </span>{' '}
            mounted shard(s)
          </span>
        )}
      </div>

      {trace.mode === 'GAS2_THREE_STAGE' && (stage1.length > 0 || stage2.length > 0) && (
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-zinc-400">
          {stage1.length > 0 && (
            <div>
              <span className="text-zinc-500">Stage 1: </span>
              {stage1.map((s, idx) => (
                <span key={s.shard_id} className="text-zinc-200">
                  {s.title} ({Math.round(s.similarity * 100)}%)
                  {idx < stage1.length - 1 ? ', ' : ''}
                </span>
              ))}
            </div>
          )}

          <div>
            <span className="text-zinc-500">Stage 2 (1-Hop CSKG): </span>
            {stage2.length > 0 ? (
              stage2.map((n, idx) => (
                <span key={n.shard_id} className="text-amber-300">
                  {n.title} [{n.relation_type}]
                  {idx < stage2.length - 1 ? ', ' : ''}
                </span>
              ))
            ) : (
              <span className="text-zinc-500">None needed</span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}