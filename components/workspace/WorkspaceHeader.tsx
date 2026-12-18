import { useState } from "react";
import { Globe, KeyRound, Laptop, Menu, SlidersHorizontal } from "lucide-react";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button, Modal, Tooltip } from "@/components/ui";
import type { Mode } from "./types";

interface HeaderProps {
  mode: Mode;
  model: string;
  models: string[];
  needsSetup: boolean;
  onSettings: () => void;
  online: boolean;
  onMenu: () => void;
  onModel: (model: string) => void;
  onOnline: (online: boolean) => void;
}

export function WorkspaceHeader({
  mode, model, models, online, needsSetup, onMenu, onModel, onOnline, onSettings,
}: HeaderProps) {
  const [settings, setSettings] = useState(false);
  function openModels() {
    setSettings(false);
    onSettings();
  }

  const controls = (
    <>
      {needsSetup ? (
        <Button variant="outline" size="sm" className="text-accent" onClick={openModels}>
          Set up online
        </Button>
      ) : (
        <select aria-label="Model" className="h-9 max-w-60 truncate rounded-lg border border-border-strong bg-surface px-2 text-sm md:max-w-[17vw]"
          value={model} title={model} onChange={(event) => onModel(event.target.value)}>
          {models.map((id) => (
            <option key={id} value={id}>
              {!online && id === "llama3-8b" ? "Llama 3.1 8B" : !online && id === "mistral-7b" ? "Mistral 7B" : id}
            </option>
          ))}
        </select>
      )}
      <div role="group" aria-label="Model access" className="flex rounded-lg bg-surface-muted p-1 [&_[role=tooltip]]:top-full [&_[role=tooltip]]:bottom-auto [&_[role=tooltip]]:pt-2">
        {[
          { enabled: false, label: "Local", icon: Laptop, hint: "Generate answers with local Ollama. Web scraping is separate." },
          { enabled: true, label: "Online", icon: Globe, hint: "Send the question and retrieved passages to your BYOK provider. Web scraping is separate." },
        ].map(({ enabled, label, icon: Icon, hint }) => (
          <Tooltip key={label} content={hint}>
            <button aria-label={label} aria-pressed={online === enabled}
              className="flex h-8 items-center gap-1.5 rounded-md px-2 text-sm text-secondary aria-pressed:bg-surface-elevated aria-pressed:text-accent aria-pressed:shadow-sm"
              onClick={() => onOnline(enabled)}>
              <Icon size={15} className="md:max-[72rem]:hidden" />{label}
            </button>
          </Tooltip>
        ))}
      </div>
      <Button variant="ghost" size="icon" aria-label="Model settings" title="Model settings" onClick={openModels}>
        <KeyRound size={17} />
      </Button>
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
