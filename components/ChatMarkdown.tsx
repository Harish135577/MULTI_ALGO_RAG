import type { ReactNode } from "react";
import { CopyButton } from "./workspace/CopyButton";

function inline(text: string) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\[\d+\])/g).map((part, index) => {
    if (index % 2 === 0) return part;
    if (part.startsWith("**")) return <strong key={index}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`")) {
      return <code key={index} className="rounded bg-surface-muted px-1 py-0.5 font-mono text-[0.9em]">{part.slice(1, -1)}</code>;
    }
    return <span key={index} className="font-medium text-accent">{part}</span>;
  });
}

function cells(line: string) {
  return line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());
}

function blocks(text: string) {
  const lines = text.split("\n");
  const output: ReactNode[] = [];
  let index = 0;
  while (index < lines.length) {
    const key = index;
    const line = lines[index++].trim();
    if (!line) continue;
    const heading = line.match(/^#{1,6}\s+(.+)/);
    if (heading) {
      output.push(<h3 key={key} className="pt-2 text-lg font-semibold tracking-tight">{inline(heading[1])}</h3>);
      continue;
    }
    if (line.includes("|") && lines[index]?.includes("|") &&
        cells(lines[index]).every((cell) => /^:?-{3,}:?$/.test(cell))) {
      index++;
      const rows = [];
      while (lines[index]?.includes("|")) rows.push(cells(lines[index++]));
      output.push(
        <div key={key} className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-left text-sm">
            <thead className="bg-surface-muted">
              <tr>{cells(line).map((value, i) => <th key={i} scope="col" className="px-3 py-2">{inline(value)}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((row, i) => (
                <tr key={i} className="border-t border-border">
                  {row.map((value, j) => <td key={j} className="px-3 py-2 align-top">{inline(value)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }
    if (line.startsWith(">")) {
      const quote = [line.slice(1).trim()];
      while (lines[index]?.trim().startsWith(">")) quote.push(lines[index++].trim().slice(1).trim());
      output.push(
        <blockquote key={key} className="border-l-2 border-accent pl-4 whitespace-pre-wrap text-secondary">
          {inline(quote.join("\n"))}
        </blockquote>
      );
      continue;
    }
    const ordered = /^\d+\.\s+/.test(line);
    const marker = ordered ? /^\d+\.\s+/ : /^[-*+]\s+/;
    if (marker.test(line)) {
      const items = [line.replace(marker, "")];
      while (index < lines.length && marker.test(lines[index].trim())) {
        items.push(lines[index++].trim().replace(marker, ""));
      }
      const entries = items.map((value, i) => <li key={i}>{inline(value)}</li>);
      output.push(ordered
        ? <ol key={key} start={parseInt(line, 10)} className="list-decimal space-y-1 pl-6">{entries}</ol>
        : <ul key={key} className="list-disc space-y-1 pl-6 marker:text-muted">{entries}</ul>);
      continue;
    }
    output.push(<p key={key}>{inline(line)}</p>);
  }
  return output;
}

export default function ChatMarkdown({ content }: { content: string }) {
  const sections = content.replaceAll("\r\n", "\n").split(/(```[\s\S]*?```)/g);
  return (
    <div className="min-w-0 space-y-3 text-[15px] leading-7 wrap-anywhere text-foreground sm:text-base">
      {sections.map((section, index) => {
        if (index % 2 === 0) return blocks(section);
        const body = section.slice(3, -3);
        const start = body.indexOf("\n");
        const language = start < 0 ? "" : body.slice(0, start).trim();
        const code = body.slice(start + 1).replace(/\n$/, "");
        return (
          <div key={index} className="overflow-hidden rounded-xl border border-border bg-surface">
            <div className="flex items-center justify-between bg-surface-muted px-3 py-1 text-xs text-secondary">
              <span>{language || "Code"}</span>
              <CopyButton text={code} label="Copy code" />
            </div>
            <pre className="overflow-x-auto p-4 font-mono text-sm leading-6"><code>{code}</code></pre>
          </div>
        );
      })}
    </div>
  );
}
