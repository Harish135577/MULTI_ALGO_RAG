import { useState, type FormEvent } from "react";
import { Button, Input, Modal, useToast } from "@/components/ui";
import type { Rack } from "../types";
import { createRack, failureMessage, webUrl } from "./api";

const fields = [
  { name: "name", label: "Rack name", type: "text", defaultValue: "" },
  { name: "url", label: "Website URL", type: "url", defaultValue: "" },
  { name: "maxDataMb", label: "Total limit (MB)", type: "number", defaultValue: "500" },
  { name: "maxFileSizeMb", label: "Per-file limit (MB)", type: "number", defaultValue: "10" },
] as const;

interface Props {
  onClose: () => void;
  onCreated: (rack: Rack) => void;
}

export function CreateRackModal({ onClose, onCreated }: Props) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const name = String(data.get("name")).trim();
    const url = String(data.get("url")).trim();
    const maxDataMb = Number(data.get("maxDataMb"));
    const maxFileSizeMb = Number(data.get("maxFileSizeMb"));
    const outputFormat = String(data.get("outputFormat"));
    const invalid: Record<string, string> = {};
    if (!name) invalid.name = "Enter a rack name.";
    if (!webUrl(url)) invalid.url = "Enter a valid http:// or https:// URL.";
    if (!Number.isFinite(maxDataMb) || maxDataMb <= 0) invalid.maxDataMb = "Enter a positive limit.";
    if (!Number.isFinite(maxFileSizeMb) || maxFileSizeMb <= 0) invalid.maxFileSizeMb = "Enter a positive limit.";
    setErrors(invalid);
    if (Object.keys(invalid).length) return;

    setBusy(true);
    try {
      const rack = await createRack({ name, url, maxDataMb, maxFileSizeMb, outputFormat });
      toast(`Created ${rack.name}.`, "success");
      onCreated(rack);
    } catch (error) {
      const message = `Could not create rack. ${failureMessage(error)}`;
      setErrors({ form: message });
      toast(message, "error");
      setBusy(false);
    }
  }

  return (
    <Modal open title="Create rack" onClose={() => { if (!busy) onClose(); }}
      footer={
        <>
          <Button variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button form="create-rack" type="submit" loading={busy}>Create rack</Button>
        </>
      }>
      <form id="create-rack" noValidate onSubmit={submit}>
        <fieldset disabled={busy} className="grid min-w-0 gap-4 sm:grid-cols-2">
          {fields.map(({ name, label, type, defaultValue }) => (
            <div key={name} className={type === "number" ? "min-w-0" : "sm:col-span-2"}>
              <Input required name={name} label={label} type={type} defaultValue={defaultValue}
                placeholder={type === "url" ? "https://example.com" : undefined}
                step={type === "number" ? "any" : undefined}
                aria-invalid={!!errors[name]} aria-describedby={errors[name] ? name + "-error" : undefined}
                onChange={() => { if (errors[name]) setErrors({ ...errors, [name]: "" }); }} />
              {errors[name] && <p role="alert" id={name + "-error"} className="mt-1 text-xs text-danger">{errors[name]}</p>}
            </div>
          ))}
          <label className="text-sm font-medium sm:col-span-2">
            Output format
            <select name="outputFormat" className="mt-1.5 h-10 w-full rounded-lg border border-border-strong bg-surface px-3 font-normal">
              <option>Markdown (.md)</option>
              <option>JSON (JSONB)</option>
              <option>CSV / JSONL</option>
            </select>
          </label>
        </fieldset>
        {errors.form && <p role="alert" className="mt-3 text-sm text-danger wrap-anywhere">{errors.form}</p>}
      </form>
    </Modal>
  );
}
