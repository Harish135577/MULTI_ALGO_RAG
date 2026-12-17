"use client";

import { Copy } from "lucide-react";
import { useToast } from "@/components/ui";

export function CopyButton({ text, label }: { text: string; label: string }) {
  const toast = useToast();
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      toast("Copied to clipboard.", "success");
    } catch {
      toast("Clipboard access unavailable. Select and copy the text manually.", "error");
    }
  }
  return (
    <button onClick={copy} aria-label={label} title={label}
      className="inline-flex items-center gap-1.5 rounded-md p-1.5 text-xs text-secondary hover:bg-surface-muted hover:text-foreground">
      <Copy size={14} />Copy
    </button>
  );
}
