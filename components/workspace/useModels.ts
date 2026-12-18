import { useEffect, useState } from "react";
import { accessFor, fetchModels, fetchProviders, type OnlineSettings } from "./llm";
import type { ModelSelection, ProviderPreset } from "./types";

const defaults = ["llama3-8b", "mistral-7b"];

export function useModels() {
  const [online, setOnline] = useState(false);
  const [localModels, setLocalModels] = useState(defaults);
  const [localModel, setLocalModel] = useState(defaults[0]);
  const [providers, setProviders] = useState<ProviderPreset[]>([]);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [settings, setSettings] = useState<OnlineSettings>({
    provider: "", baseUrl: "", model: "", models: [], key: "",
  });

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    fetchModels("ollama", "", "", signal).then((ids) => {
      if (signal.aborted || !ids.length) return;
      setLocalModels(ids);
      setLocalModel((current) => {
        if (ids.includes(current)) return current;
        const preferred = current === "mistral-7b" ? "mistral" : "llama3.1";
        return ids.find((id) => id === preferred || id === `${preferred}:latest`) ?? ids[0];
      });
    }).catch(() => {
      if (!signal.aborted) setLocalModels(defaults);
    });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    fetchProviders(signal).then((items) => {
      if (signal.aborted) return;
      setProviders(items);
      setFailed(!items.length);
    }).catch(() => {
      if (!signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [attempt]);

  function reload() {
    setFailed(false);
    setAttempt((value) => value + 1);
  }

  function select(model: string) {
    if (online) setSettings((current) => ({ ...current, model }));
    else setLocalModel(model);
  }

  const selection: ModelSelection = online ? {
    online, model: settings.model, llm_provider: settings.provider,
    ...(settings.baseUrl && { llm_base_url: settings.baseUrl }),
  } : { online, model: localModel, llm_provider: "ollama" };

  function access(request: ModelSelection) {
    return accessFor(request, settings, providers);
  }

  const onlineModels = settings.model && !settings.models.includes(settings.model)
    ? [settings.model, ...settings.models] : settings.models;
  const models = online ? onlineModels : localModels;
  return { online, setOnline, models, select, selection, settings, setSettings, providers, failed, reload, access };
}
