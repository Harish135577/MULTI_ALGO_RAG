'use client';

import React from 'react';

interface ChatMarkdownProps {
  content: string;
}

function renderInline(text: string): React.ReactNode[] {
  // Matches **bold**, `inline code`, or [1] style RAG citations
  const tokenRegex = /(\*\*[^*]+\*\*|`[^`]+`|\[\d+\])/g;
  const parts = text.split(tokenRegex);

  return parts.map((part, idx) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-zinc-100">
          {part.slice(2, -2)}
        </strong>
      );
    }

    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return (
        <code
          key={idx}
          className="rounded bg-zinc-800/90 px-1.5 py-0.5 font-mono text-[12px] text-teal-300 border border-zinc-700/60"
        >
          {part.slice(1, -1)}
        </code>
      );
    }

    if (/^\[\d+\]$/.test(part)) {
      return (
        <span
          key={idx}
          className="mx-0.5 inline-flex items-center rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[11px] font-medium text-amber-300 border border-amber-500/30"
        >
          {part}
        </span>
      );
    }

    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

function renderTextBlock(block: string, blockKey: number) {
  const lines = block.split('\n');

  return (
    <div key={blockKey} className="space-y-1.5">
      {lines.map((rawLine, lineIdx) => {
        const line = rawLine.trim();
        if (!line) {
          return <div key={lineIdx} className="h-1.5" />;
        }

        // Headings: #, ##, ###
        const headingMatch = line.match(/^(#{1,3})\s+(.*)$/);
        if (headingMatch) {
          return (
            <h4 key={lineIdx} className="pt-1 text-sm font-semibold text-teal-300">
              {renderInline(headingMatch[2])}
            </h4>
          );
        }

        // Unordered list items: * item or - item
        const bulletMatch = line.match(/^[\*\-]\s+(.*)$/);
        if (bulletMatch) {
          return (
            <div key={lineIdx} className="flex items-start gap-2 pl-2">
              <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-teal-400" />
              <span className="leading-relaxed text-zinc-200">
                {renderInline(bulletMatch[1])}
              </span>
            </div>
          );
        }

        // Numbered list items: 1. item
        const numMatch = line.match(/^(\d+\.)\s+(.*)$/);
        if (numMatch) {
          return (
            <div key={lineIdx} className="flex items-start gap-2 pl-2">
              <span className="shrink-0 font-mono text-xs text-teal-400 mt-0.5">
                {numMatch[1]}
              </span>
              <span className="leading-relaxed text-zinc-200">
                {renderInline(numMatch[2])}
              </span>
            </div>
          );
        }

        return (
          <p key={lineIdx} className="leading-relaxed text-zinc-200">
            {renderInline(line)}
          </p>
        );
      })}
    </div>
  );
}

export default function ChatMarkdown({ content }: ChatMarkdownProps) {
  // Split fenced code blocks ```lang ... ``` from normal text
  const segments = content.split(/(```[\s\S]*?```)/g);

  return (
    <div className="space-y-3 text-sm">
      {segments.map((segment, index) => {
        if (segment.startsWith('```') && segment.endsWith('```')) {
          const inner = segment.slice(3, -3);
          const firstNewline = inner.indexOf('\n');
          const language =
            firstNewline !== -1 ? inner.slice(0, firstNewline).trim() : 'code';
          const codeBody =
            firstNewline !== -1 ? inner.slice(firstNewline + 1).trimEnd() : inner.trim();

          return (
            <div
              key={index}
              className="overflow-hidden rounded-lg border border-zinc-700/70 bg-zinc-950/90"
            >
              <div className="flex items-center justify-between border-b border-zinc-800 bg-zinc-900/80 px-3 py-1.5">
                <span className="font-mono text-[11px] uppercase tracking-wider text-zinc-400">
                  {language || 'code'}
                </span>
              </div>
              <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed text-teal-200">
                <code>{codeBody}</code>
              </pre>
            </div>
          );
        }

        if (!segment.trim()) {
          return null;
        }

        return renderTextBlock(segment, index);
      })}
    </div>
  );
}