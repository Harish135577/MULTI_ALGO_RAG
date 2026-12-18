"use client";

import { Suspense, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { loadPipelineConfig, storageKey, type PipelineConfig } from "@/components/pipeline/stages";
import PipelineCanvas from "@/components/PipelineCanvas";
import { ChatComposer } from "@/components/workspace/ChatComposer";
import { ChatEmptyState } from "@/components/workspace/ChatEmptyState";
import { ChatMessageList } from "@/components/workspace/ChatMessageList";
import { ScrapingLibraryModal } from "@/components/workspace/scraping/ScrapingLibraryModal";
import { SourceChipBar } from "@/components/workspace/SourceChipBar";
import { WorkspaceHeader } from "@/components/workspace/WorkspaceHeader";
import { WorkspaceSidebar } from "@/components/workspace/WorkspaceSidebar";
import { useChat } from "@/components/workspace/useChat";
import { useSources } from "@/components/workspace/useSources";

function Workspace({ initialShards, scrapingOnly }: { initialShards: string[]; scrapingOnly: boolean }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [panel, setPanel] = useState<"library" | "pipeline" | null>(null);
  const [model, setModel] = useState("llama3-8b");
  const [online, setOnline] = useState(false);
  const [draft, setDraft] = useState("");
  const [session, setSession] = useState(0);
  const input = useRef<HTMLTextAreaElement>(null);
  const [pipelineConfig, setPipelineConfig] = useState(loadPipelineConfig);
  const chat = useChat(pipelineConfig);
  const { sources, mode, library, shardIds, rackIds, remove } = useSources(initialShards, scrapingOnly);

  function applyPipeline(config: PipelineConfig) {
    setPipelineConfig(config);
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(config));
    } catch {
      // Private browsing may only allow in-memory settings.
    }
    setPanel(null);
  }

  function openLibrary() {
    library.actions.setNotice("");
    library.refresh();
    setPanel("library");
  }

  function newChat() {
    chat.reset();
    setDraft("");
    setSession((value) => value + 1);
    requestAnimationFrame(() => input.current?.focus());
  }

  function send() {
    void chat.send({
      query: draft.trim(),
      rack_ids: rackIds,
      shard_ids: shardIds,
      model,
      online,
      top_k: 5,
    });
    setDraft("");
    input.current?.focus();
  }

  return (
    <div className="relative flex h-dvh overflow-hidden bg-background font-sans text-foreground">
      <WorkspaceSidebar mobileOpen={mobileOpen} closeMobile={() => setMobileOpen(false)}
        rackCount={rackIds.length} libraryOpen={panel === "library"} pipelineOpen={panel === "pipeline"}
        newChat={newChat} openLibrary={openLibrary} openPipeline={() => setPanel("pipeline")} />
      <div className="flex min-w-0 flex-1 flex-col">
        <WorkspaceHeader mode={mode} model={model} online={online} onMenu={() => setMobileOpen(true)}
          onModel={setModel} onOnline={(web) => {
            if (web === online) return;
            setOnline(web);
            setModel(web ? "gemini-1.5-pro" : "llama3-8b");
          }} />
        <main className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 sm:px-6">
          {chat.turns.length ? (
            <ChatMessageList turns={chat.turns} sending={chat.sending}
              onRetry={chat.retry} />
          ) : (
            <ChatEmptyState mode={mode} sources={sources} onManage={openLibrary} onPrompt={(text) => {
              setDraft(text);
              input.current?.focus();
            }} />
          )}
        </main>
        <div className="max-h-[58dvh] shrink-0 overflow-y-auto px-4 pt-2 pb-5 sm:px-6 sm:pb-7">
          <div className="mx-auto max-w-[820px]">
            <SourceChipBar mode={mode} sources={sources} onManage={openLibrary} onRemove={remove} />
            <ChatComposer key={session} input={input} value={draft} onChange={setDraft} onSend={send}
              onCancel={chat.cancel} sending={chat.sending} needsRack={scrapingOnly && !rackIds.length} mode={mode} />
          </div>
        </div>
      </div>
      {panel === "library" && (
        <ScrapingLibraryModal onClose={() => setPanel(null)} library={library} />
      )}
      {panel === "pipeline" && <PipelineCanvas applied={pipelineConfig} onApply={applyPipeline} onClose={() => setPanel(null)} />}
    </div>
  );
}

function WorkspaceRoute() {
  const params = useSearchParams();
  const scrapingOnly = params.get("mode") === "scraping_only";
  const shards = scrapingOnly ? "" : params.get("shards") ?? "";
  const ids = Array.from(new Set(shards.split(",").filter(Boolean)));
  return <Workspace key={JSON.stringify([scrapingOnly, ids])} initialShards={ids} scrapingOnly={scrapingOnly} />;
}

export default function WorkspacePage() {
  return (
    <Suspense fallback={<p role="status" className="m-auto text-sm text-muted">Loading workspace…</p>}>
      <WorkspaceRoute />
    </Suspense>
  );
}
