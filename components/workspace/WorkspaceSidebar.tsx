import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Database, Globe, Layers3, PanelLeftClose, PanelLeftOpen, SquarePen, Workflow, X } from "lucide-react";
import { Button } from "@/components/ui";
import { RecentChats, type HistoryProps } from "./RecentChats";

interface SidebarProps {
  history: HistoryProps;
  mobileOpen: boolean;
  closeMobile: () => void;
  newChat: () => void;
  rackCount: number;
  libraryOpen: boolean;
  pipelineOpen: boolean;
  openLibrary: () => void;
  openPipeline: () => void;
}

export function WorkspaceSidebar({
  history, mobileOpen, closeMobile, newChat, rackCount, libraryOpen, pipelineOpen, openLibrary, openPipeline,
}: SidebarProps) {
  const [collapsed, setCollapsed] = useState(false);
  const drawer = useRef<HTMLDialogElement>(null);
  const compact = collapsed && !mobileOpen;
  const row = `flex h-10 w-full items-center rounded-lg text-sm font-medium text-secondary hover:bg-surface-muted hover:text-foreground aria-pressed:bg-accent-soft aria-pressed:text-accent ${compact ? "justify-center" : "gap-2.5 px-2"}`;

  useEffect(() => {
    const dialog = drawer.current;
    if (!mobileOpen || !dialog) return;
    dialog.showModal();
    return () => dialog.close();
  }, [mobileOpen]);

  function choose(action: () => void) {
    closeMobile();
    action();
  }

  const navigation = (
    <div className="flex h-full flex-col bg-surface">
      <div className={`flex h-16 shrink-0 items-center ${compact ? "justify-center" : "justify-between pl-4 pr-2"}`}>
        {!compact && (
          <Link href="/" className="flex items-center gap-2 text-sm font-bold tracking-wide">
            <span className="grid size-8 place-items-center rounded-lg bg-accent text-white dark:text-background">
              <Layers3 size={20} />
            </span>
            MULTI ALGO RAG
          </Link>
        )}
        {mobileOpen ? (
          <Button variant="ghost" size="icon" aria-label="Close navigation" onClick={closeMobile}><X size={18} /></Button>
        ) : (
          <Button variant="ghost" size="icon" aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setCollapsed(!collapsed)}>
            {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
          </Button>
        )}
      </div>
      <nav aria-label="Workspace navigation" className={`space-y-1 overflow-y-auto pt-3 ${compact ? "px-2" : "px-3"}`}>
        <Button className="mb-5 w-full" size={compact ? "icon" : "md"} title="New chat"
          aria-label="New chat" onClick={() => choose(newChat)}>
          <SquarePen size={17} />{!compact && "New chat"}
        </Button>
        <Link className={row} aria-label="Knowledge sources" title="Knowledge sources" href="/" onClick={closeMobile}>
          <Database size={17} />{!compact && "Knowledge sources"}
        </Link>
        <button className={row} aria-pressed={libraryOpen} aria-label={`Web scraping library, ${rackCount} mounted`}
          title={`Web scraping library (${rackCount})`} onClick={() => choose(openLibrary)}>
          <Globe size={17} />
          {!compact && <>Web scraping library<span className="ml-auto rounded-md bg-surface-muted px-2 text-xs leading-5">{rackCount}</span></>}
        </button>
        <button className={row} aria-pressed={pipelineOpen} aria-label="Pipeline configuration"
          title="Pipeline configuration" onClick={() => choose(openPipeline)}>
          <Workflow size={17} />{!compact && "Pipeline configuration"}
        </button>
      </nav>
      {!compact && <RecentChats {...history} onSelect={id => choose(() => history.onSelect(id))} />}
    </div>
  );

  return (
    <>
      <aside className={`hidden shrink-0 border-r border-border md:block ${collapsed ? "w-[60px]" : "w-64"}`}>
        {!mobileOpen && navigation}
      </aside>
      <dialog ref={drawer} aria-label="Navigation" onCancel={closeMobile}
        onClick={(e) => { if (e.target === e.currentTarget) closeMobile(); }}
        className="m-0 h-dvh max-h-none w-64 bg-surface p-0 text-foreground backdrop:bg-black/40 motion-safe:transition-transform motion-safe:starting:-translate-x-full">
        {mobileOpen && navigation}
      </dialog>
    </>
  );
}
