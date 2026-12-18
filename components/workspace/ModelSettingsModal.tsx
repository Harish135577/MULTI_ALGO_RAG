import { useEffect, useRef, useState } from "react";
import { Eye, EyeOff, ShieldCheck } from "lucide-react";
import { Badge, Button, Input, Modal, SearchInput } from "@/components/ui";
import { fetchModels, probeModel, providerError, ProviderFailure, validCustomUrl, type OnlineSettings } from "./llm";
import type { ProviderPreset } from "./types";

interface SettingsProps {
  providers: ProviderPreset[];
  applied: OnlineSettings;
  failed: boolean;
  onReload: () => void;
  onApply: (settings: OnlineSettings) => void;
  onClose: () => void;
}

export function ModelSettingsModal({ providers, applied, failed, onReload, onApply, onClose }: SettingsProps) {
  const [draft, setDraft] = useState(applied);
  const [visible, setVisible] = useState(false);
  const [search, setSearch] = useState("");
  const [pending, setPending] = useState<"models" | "test" | null>(null);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  const preset = providers.find((item) => item.id === draft.provider) ?? providers[0];
  const custom = preset?.id === "custom";
  const settings: OnlineSettings = {
    provider: preset?.id ?? "",
    baseUrl: custom ? draft.baseUrl.trim().replace(/\/+$/, "") : "",
    model: draft.model.trim(),
    models: draft.models,
    key: draft.key.trim(),
  };
  const invalidUrl = custom && !validCustomUrl(settings.baseUrl);
  const missingKey = preset?.requires_api_key && !preset.env_key_configured && !settings.key;
  const unsafe = Boolean(settings.key && (
    settings.baseUrl.includes(settings.key) || settings.model.includes(settings.key)
  ));
  const blocked = !preset || invalidUrl || unsafe || Boolean(pending);
  const filtered = draft.models.filter((id) => id.toLowerCase().includes(search.trim().toLowerCase()));

  function edit(change: Partial<OnlineSettings>) {
    active.current?.abort();
    setPending(null);
    setFeedback(null);
    setDraft((current) => ({ ...current, ...change }));
  }

  function changeEndpoint(provider: string, baseUrl = "") {
    setVisible(false);
    setSearch("");
    edit({ provider, baseUrl, key: "", model: "", models: [] });
  }

  async function run(action: "models" | "test") {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    const { signal } = controller;
    setPending(action);
    setFeedback(null);
    try {
      if (action === "models") {
        const models = await fetchModels(settings.provider, settings.baseUrl, settings.key, signal);
        if (signal.aborted) return;
        setSearch("");
        setDraft((current) => ({ ...current, models, model: current.model || models[0] || "" }));
        setFeedback({ ok: models.length > 0, text: models.length
          ? `${models.length} model${models.length === 1 ? "" : "s"} available.`
          : "No models listed. Enter a model ID manually." });
      } else {
        const result = await probeModel(settings, signal);
        if (signal.aborted) return;
        const message = result.ok ? "Connected" : `Connection failed. ${providerError(result.error)}`;
        setFeedback({ ok: result.ok, text: `${message} · ${Math.round(result.latency_ms)} ms` });
      }
    } catch (error) {
      if (signal.aborted) return;
      const message = error instanceof ProviderFailure ? error.message : "Could not reach the workspace API.";
      setFeedback({ ok: false, text: action === "models" ? `${message} You can also enter a model ID.` : message });
    } finally {
      if (!signal.aborted) setPending(null);
    }
  }

  return (
    <Modal open title="Model settings" onClose={onClose} footer={
      <>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button disabled={blocked || !settings.model} onClick={() => onApply(settings)}>Apply</Button>
      </>
    }>
      {!preset ? (
        <div role="status" className="flex items-center justify-between text-sm text-secondary">
          {failed ? "Could not load providers." : "Loading providers…"}
          {failed && <Button size="sm" variant="outline" onClick={onReload}>Retry</Button>}
        </div>
      ) : (
        <div className="space-y-4">
          <label className="block text-sm font-medium">Online provider
            <select value={preset.id} onChange={(event) => changeEndpoint(event.target.value)}
              className="mt-1.5 h-10 w-full rounded-lg border border-border-strong bg-surface px-3 font-normal">
              {providers.map((item) => <option key={item.id} value={item.id}>{item.display_name}</option>)}
            </select>
          </label>
          <div>
            <Input label="Base URL" type="url" readOnly={!custom} autoComplete="off" spellCheck={false}
              className="read-only:bg-surface-muted read-only:text-secondary"
              placeholder="http://127.0.0.1:1234/v1"
              value={custom ? draft.baseUrl : preset.default_base_url ?? ""}
              onChange={(event) => changeEndpoint(preset.id, event.target.value)} />
            {custom && <p className="mt-1 text-xs text-secondary">Use HTTPS or a local gateway. Changing the URL clears the key.</p>}
            {invalidUrl && draft.baseUrl && <p role="alert" className="mt-1 text-xs text-danger">Enter a base URL without credentials or query parameters.</p>}
          </div>
          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <label className="text-sm font-medium" htmlFor="provider-key">API key{!preset.requires_api_key && " (optional)"}</label>
              <Button size="sm" variant="ghost" disabled={!draft.key} onClick={() => {
                setVisible(false);
                edit({ key: "", models: [] });
              }}>Clear key</Button>
            </div>
            <div className="relative">
              <Input id="provider-key" className="pr-12" type={visible ? "text" : "password"} autoComplete="off"
                spellCheck={false} autoCapitalize="none" value={draft.key}
                placeholder={preset.env_key_configured ? "Use server key" : "Enter API key"}
                onChange={(event) => edit({ key: event.target.value, models: [] })} />
              <Button size="icon" variant="ghost" className="absolute right-0 top-0"
                aria-label={visible ? "Hide API key" : "Show API key"} onClick={() => setVisible(!visible)}>
                {visible ? <EyeOff size={16} /> : <Eye size={16} />}
              </Button>
            </div>
            {preset.env_key_configured && <p className="mt-2 text-xs text-secondary">
              <Badge variant="success">Server .env key available</Badge> Your key overrides it for this session.
            </p>}
          </div>
          <div className="flex items-start gap-2 rounded-lg bg-surface-muted p-3 text-xs leading-5 text-secondary">
            <ShieldCheck size={16} className="mt-0.5 shrink-0 text-accent" />
            API keys are held in browser memory for this tab only and are never saved to storage or the database.
          </div>
          <div className="flex items-end gap-2">
            <div className="min-w-0 flex-1">
              <Input label="Model ID" placeholder="Enter a model ID" autoComplete="off" spellCheck={false}
                value={draft.model} onChange={(event) => edit({ model: event.target.value })} />
            </div>
            <Button variant="outline" disabled={blocked || missingKey} loading={pending === "models"}
              onClick={() => void run("models")}>Fetch models</Button>
          </div>
          {draft.models.length > 0 && (
            <div className="space-y-2">
              <SearchInput label="Search models" placeholder="Search models" value={search}
                onChange={(event) => setSearch(event.target.value)} onClear={() => setSearch("")} />
              {filtered.length ? (
                <select aria-label="Available models" size={Math.min(5, Math.max(2, filtered.length))}
                  className="w-full rounded-lg border border-border bg-surface p-1 text-sm [&>option]:p-1.5"
                  value={draft.model} onChange={(event) => edit({ model: event.target.value })}>
                  {filtered.map((id) => <option key={id} value={id}>{id}</option>)}
                </select>
              ) : <p className="text-xs text-secondary">No matching models.</p>}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <Button size="sm" variant="outline" disabled={blocked || missingKey || !settings.model}
              loading={pending === "test"} onClick={() => void run("test")}>Test connection</Button>
            <p role="status" className={`min-w-36 flex-1 text-xs ${feedback ? feedback.ok ? "text-success" : "text-danger" : "text-secondary"}`}>
              {unsafe ? "Remove the API key from the URL or model ID." : missingKey ? "An API key is required to connect." : feedback?.text}
            </p>
          </div>
        </div>
      )}
    </Modal>
  );
}
