import { FolderCog, Layers3, Plus, UploadCloud } from "lucide-react";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Badge, Button } from "@/components/ui";

interface HeaderProps {
  onAutoUpload: () => void;
  onManage: () => void;
  onCreate: () => void;
}

export function KnowledgeHeader({ onAutoUpload, onManage, onCreate }: HeaderProps) {
  return (
    <header className="sticky top-0 z-40 border-b border-border bg-surface">
      <div className="mx-auto flex h-16 max-w-[1360px] items-center gap-1 px-3 sm:gap-3 sm:px-6 lg:px-8">
        <div className="mr-auto flex items-center gap-2.5">
          <span className="grid size-9 place-items-center rounded-xl bg-accent text-white dark:text-background">
            <Layers3 size={22} />
          </span>
          <span className="sr-only text-sm font-bold tracking-wide sm:not-sr-only">MULTI ALGO RAG</span>
          <span className="hidden lg:inline"><Badge>AMFS Engine</Badge></span>
        </div>
        <Button variant="ghost" className="max-md:px-2!" title="Auto-upload" onClick={onAutoUpload}>
          <UploadCloud size={17} /><span className="max-md:sr-only">Auto-upload</span>
        </Button>
        <Button variant="outline" className="max-md:px-2!" title="Manage library" onClick={onManage}>
          <FolderCog size={17} /><span className="max-md:sr-only">Manage library</span>
        </Button>
        <Button className="max-sm:px-2!" title="Add shard" onClick={onCreate}>
          <Plus size={17} /><span className="max-sm:sr-only">Add shard</span>
        </Button>
        <div className="sm:ml-1 sm:border-l sm:border-border sm:pl-4"><ThemeToggle /></div>
      </div>
    </header>
  );
}
