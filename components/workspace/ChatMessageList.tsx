import { useEffect, useRef } from "react";
import { BookOpen, Layers3, RotateCcw } from "lucide-react";
import ChatMarkdown from "@/components/ChatMarkdown";
import Gas2TraceBadge from "@/components/Gas2TraceBadge";
import { Badge, Button, Skeleton } from "@/components/ui";
import { CopyButton } from "./CopyButton";
import type { ChatResponse, Turn } from "./types";

function Sources({ response }: { response: ChatResponse }) {
  if (!response.sources?.length) return null;
  return (
    <details className="text-sm text-secondary">
      <summary className="cursor-pointer py-1.5 text-xs font-medium hover:text-foreground">
        <BookOpen size={14} className="mx-1 inline" /> Sources ({response.sources.length})
        {response.chunks_used != null && ` · ${response.chunks_used} chunks used`}
      </summary>
      <ul className="my-1 divide-y divide-border rounded-lg border border-border bg-surface px-3">
        {response.sources.map(({ title_or_url: name, source_type: type, score }, index) => (
          <li key={index} className="flex flex-wrap items-center gap-2 py-3">
            <Badge variant="accent">{type}</Badge>
            <span className="min-w-32 flex-1 wrap-anywhere">
              {/^https?:\/\//i.test(name)
                ? <a className="text-accent hover:underline" href={name} target="_blank" rel="noopener noreferrer">{name}</a>
                : name}
            </span>
            <span className="font-mono text-xs">Score {score}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

interface ListProps {
  turns: Turn[];
  sending: boolean;
  onRetry: (index: number) => void;
}

export function ChatMessageList({ turns, sending, onRetry }: ListProps) {
  const last = useRef<HTMLDivElement>(null);
  useEffect(() => {
    last.current?.scrollIntoView({ block: "start" });
  }, [turns.length]);

  return (
    <div role="log" aria-label="Conversation" className="mx-auto max-w-[820px] space-y-9 py-7">
      {turns.map(({ request, response, error, cancelled }, index) => (
        <div key={index} ref={index === turns.length - 1 ? last : null} className="scroll-mt-6 space-y-5">
          <article aria-label="You" className="ml-auto flex max-w-[88%] flex-col items-end gap-1">
            <p className="rounded-2xl rounded-tr-md bg-accent-soft px-4 py-3 text-[15px] leading-6 wrap-anywhere whitespace-pre-wrap">
              {request.query}
            </p>
            <CopyButton text={request.query} label="Copy question" />
          </article>
          <article aria-label="Assistant" className="flex gap-3">
            <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-accent text-white dark:text-background">
              <Layers3 size={18} />
            </span>
            <div className="min-w-0 flex-1">
              {response ? (
                <>
                  {response.answer.trim() ? <ChatMarkdown content={response.answer} /> : (
                    <p className="text-sm text-secondary">
                      {response.sources.length ? "Sources only. Synthesis is off." :
                        request.pipeline_config.stage_mask & 4 ? "No matching sources found." : "Retrieval and synthesis are off."}
                    </p>
                  )}
                  <div className="mt-4 border-t border-border pt-2">
                    <Sources response={response} />
                    <Gas2TraceBadge trace={response.gas2_trace} meta={response.pase_meta} />
                    {response.answer.trim() && <CopyButton text={response.answer} label="Copy answer" />}
                  </div>
                </>
              ) : error || cancelled ? (
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <p className={error ? "text-danger" : "text-secondary"}>{error || "Request stopped."}</p>
                  <Button variant="outline" size="sm" disabled={sending} onClick={() => onRetry(index)}>
                    <RotateCcw size={14} />Retry
                  </Button>
                </div>
              ) : (
                <div role="status" className="space-y-2 pt-1 text-sm text-secondary">
                  Waiting for an answer…
                  <Skeleton className="mt-3 h-2 w-3/4" />
                  <Skeleton className="h-2 w-1/2" />
                </div>
              )}
            </div>
          </article>
        </div>
      ))}
    </div>
  );
}
