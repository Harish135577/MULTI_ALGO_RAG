export interface ShardItem {
  id: string;
  title: string;
  category: string;
  docCount: number;
  storageSize: string;
  syncStatus: string;
  isEncrypted: boolean;
  createdAt?: string;
  updatedAt?: string;
}

export interface ShardDocument {
  id: string;
  shardId: string;
  filename: string;
  fileType: string;
  fileSize: number;
  routingStatus: string;
  routingConfidence: number | null;
  diaLevel?: string;
  status: string;
  createdAt: string;
}

export interface AutoRouteResult {
  warning?: string;
  filename: string;
  action: string;
  shard_id?: string;
  shard_title?: string;
  confidence: number;
  chunks_stored: number;
  error?: string;
}

export type ShardAction = "open" | "rename" | "lock" | "unlock" | "delete";

export interface ShardProps {
  shard: ShardItem;
  selected: boolean;
  onToggle: () => void;
  onAction: (action: ShardAction) => void;
}

export const selectStyle = "h-10 min-w-0 rounded-lg border border-border-strong bg-surface px-3 text-sm text-foreground";

export function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(2)} MB`;
}

export function timestamp(value?: string) {
  if (!value) return 0;
  return Date.parse(/Z$|[+-]\d{2}:?\d{2}$/i.test(value) ? value : value + "Z") || 0;
}

export function formatDate(value: string, withTime = false) {
  return new Date(timestamp(value)).toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    dateStyle: "medium",
    timeStyle: withTime ? "short" : undefined,
  });
}
