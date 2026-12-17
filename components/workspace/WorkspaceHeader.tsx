import { useState } from "react";
import { Globe, Laptop, Menu, SlidersHorizontal } from "lucide-react";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button, Modal, Tooltip } from "@/components/ui";
import type { Mode } from "./types";

interface HeaderProps {
  mode: Mode;
  model: string;
  online: boolean;
  onMenu: () => void;
  onModel: (model: string) => void;
  onOnline: (online: boolean) => void;
}

export function WorkspaceHeader({ mode, model, online, onMenu, onModel, onOnline }: HeaderProps) {
  const [settings, setSettings] = useState(false);
  const controls = (
    <>
      <select aria-label="Model" className="h-9 rounded-lg border border-border-strong bg-surface px-2 text-sm"
        value={model} onChange={(e) => onModel(e.target.value)}>
        <optgroup label="Local">
          <option value="llama3-8b">Llama 3.1 8B</option>
          <option value="mistral-7b">Mistral 7B</option>
        </optgroup>
        {online && (
          <optgroup label="Cloud">
            <option value="gemini-1.5-pro">Gemini 1.5 Pro</option>
            <option value="gpt-4o">GPT-4o</option>
          </optgroup>
        )}
      </select>
      <div role="group" aria-label="Model access" className="flex rounded-lg bg-surface-muted p-1 [&_[role=tooltip]]:top-full [&_[role=tooltip]]:bottom-auto [&_[role=tooltip]]:pt-2">
        {[
          { web: false, label: "Local model", icon: Laptop, hint: "Request a local model for this question." },
          { web: true, label: "Web access", icon: Globe, hint: "Request online access. Availability depends on the backend." },
        ].map(({ web, label, icon: Icon, hint }) => (
          <Tooltip key={label} content={hint}>
            <button aria-label={label} aria-pressed={online === web}
              className="flex h-8 items-center gap-1.5 rounded-md px-2 text-sm text-secondary aria-pressed:bg-surface-elevated aria-pressed:text-accent aria-pressed:shadow-sm"
              onClick={() => onOnline(web)}>
              <Icon size={15} /><span className="md:max-[72rem]:sr-only">{label}</span>
            </button>
          </Tooltip>
        ))}
      </div>
      <ThemeToggle />
    </>
  );

  return (
    <header className="relative z-10 flex h-16 shrink-0 items-center gap-2 border-b border-border bg-surface px-3 lg:px-6">
      <Button size="icon" variant="ghost" className="md:hidden!" aria-label="Open navigation" onClick={onMenu}>
        <Menu size={19} />
      </Button>
      <div className="mr-auto min-w-0">
        <h1 className="truncate text-base font-semibold tracking-tight">Chat workspace</h1>
        <p className="truncate text-xs text-secondary">{mode}</p>
      </div>
      <div className="hidden items-center gap-2 md:flex lg:gap-3">{controls}</div>
      <Button variant="outline" size="sm" className="md:hidden!" onClick={() => setSettings(true)}>
        <SlidersHorizontal size={15} />Settings
      </Button>
      {settings && (
        <Modal open title="Workspace settings" size="sm" onClose={() => setSettings(false)}>
          <div className="flex flex-col items-center gap-5">{controls}</div>
        </Modal>
      )}
    </header>
  );
}
