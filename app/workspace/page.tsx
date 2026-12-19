"use client";

import { Suspense, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { loadPipelineConfig, storageKey, type PipelineConfig } from "@/components/pipeline/stages";
import PipelineCanvas from "@/components/PipelineCanvas";
import { ChatComposer } from "@/components/workspace/ChatComposer";
import { ChatEmptyState } from "@/components/workspace/ChatEmptyState";
import { ChatMessageList } from "@/components/workspace/ChatMessageList";
import { ScrapingLibraryModal } from "@/components/workspace/scraping/ScrapingLibraryModal";
import { ModelSettingsModal } from "@/components/workspace/ModelSettingsModal";
import { useModels } from "@/components/workspace/useModels";
import { Button } from "@/components/ui";
import { SourceChipBar } from "@/components/workspace/SourceChipBar";
import { WorkspaceHeader } from "@/components/workspace/WorkspaceHeader";
import { WorkspaceSidebar } from "@/components/workspace/WorkspaceSidebar";
import { useChat } from "@/components/workspace/useChat";
import { useSources } from "@/components/workspace/useSources";

function Workspace() {
  const params = useSearchParams();
  const scrapingOnly = params.get("mode") === "scraping_only";
  const shards = scrapingOnly ? "" : params.get("shards") ?? "";
  const initialShards = Array.from(new Set(shards.split(",").filter(Boolean)));
  const [mobileOpen, setMobileOpen] = useState(false);
  const [panel, setPanel] = useState<"library" | "pipeline" | "models" | null>(null);
  const models = useModels();
  const [draft, setDraft] = useState("");
  const [session, setSession] = useState(0);
  const input = useRef<HTMLTextAreaElement>(null);
  const [pipelineConfig, setPipelineConfig] = useState(loadPipelineConfig);
  const { sources, mode, library, shardIds, rackIds, remove, restore } = useSources(initialShards, scrapingOnly);
  const chat = useChat(pipelineConfig, models.access, params.get("chat") || null, restore);
  const restoring = chat.loading || (Boolean(chat.chatId) && library.loading);
  const setup = models.access(models.selection).notice;
  const notice = chat.notice || setup;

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

  function selectChat(id: string | null) {
    if (id && id === chat.chatId) return;
    chat.select(id);
    setDraft("");
    setSession((value) => value + 1);
    requestAnimationFrame(() => input.current?.focus());
  }

  function send() {
    const sent = chat.send({
      query: draft.trim(),
      rack_ids: rackIds,
      shard_ids: shardIds,
      ...models.selection,
      top_k: 5,
    });
    if (!sent) return;
    setDraft("");
    input.current?.focus();
  }

  return (
    <div className="relative flex h-dvh overflow-hidden bg-background font-sans text-foreground">
      <WorkspaceSidebar mobileOpen={mobileOpen} closeMobile={() => setMobileOpen(false)}
        rackCount={rackIds.length} libraryOpen={panel === "library"} pipelineOpen={panel === "pipeline"}
        history={{ activeId: chat.chatId, revision: chat.revision, onSelect: selectChat }}
        newChat={() => selectChat(null)} openLibrary={openLibrary} openPipeline={() => setPanel("pipeline")} />
      <div className="flex min-w-0 flex-1 flex-col">
        <WorkspaceHeader mode={mode} model={models.selection.model} models={models.models} online={models.online}
          needsSetup={Boolean(setup)} onSettings={() => setPanel("models")} onMenu={() => setMobileOpen(true)}
          onModel={models.select} onOnline={(online) => {
            chat.dismissNotice();
            models.setOnline(online);
          }} />
        <main className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 sm:px-6">
          {chat.loading ? (
            <p role="status" className="py-12 text-center text-sm text-muted">Loading conversation…</p>
          ) : chat.turns.length ? (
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
            {!restoring && <SourceChipBar mode={mode} sources={sources} onManage={openLibrary}
              onRemove={source => chat.saveMounts(remove(source))} />}
            {notice && (
              <div role="status" className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-sm text-secondary">
                {notice}
                <Button variant="outline" size="sm" onClick={() => setPanel("models")}>Model settings</Button>
              </div>
            )}
            {!restoring && <ChatComposer key={session} input={input} value={draft} onChange={setDraft} onSend={send}
              onCancel={chat.cancel} sending={chat.sending} needsRack={scrapingOnly && !rackIds.length} mode={mode} />}
          </div>
        </div>
      </div>
      {panel === "models" && (
        <ModelSettingsModal providers={models.providers} applied={models.settings} failed={models.failed}
          onReload={models.reload} onClose={() => setPanel(null)} onApply={(settings) => {
            models.setSettings(settings);
            chat.dismissNotice();
            setPanel(null);
          }} />
      )}
      {panel === "library" && (
        <ScrapingLibraryModal onClose={() => setPanel(null)} library={{
          ...library,
          apply(ids) {
            library.apply(ids);
            chat.saveMounts({ shard_ids: shardIds, rack_ids: ids });
          },
        }} />
      )}
      {panel === "pipeline" && <PipelineCanvas applied={pipelineConfig} onApply={applyPipeline} onClose={() => setPanel(null)} />}
    </div>
  );
}

export default function WorkspacePage() {
  return (
    <Suspense fallback={<p role="status" className="m-auto text-sm text-muted">Loading workspace…</p>}>
      <Workspace />
    </Suspense>
  );
}
