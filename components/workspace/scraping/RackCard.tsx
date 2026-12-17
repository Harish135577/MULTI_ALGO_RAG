import {
  CrawlFeedback, LastCrawl, RackActions, RackCheckbox, RackLimits, RackName, RackStatus, type RackProps,
} from "./RackDetails";

export function RackCard({ rack, controls }: RackProps) {
  const selected = controls.selected.has(rack.id);
  return (
    <article className={`min-w-0 space-y-3 rounded-xl border p-3 text-sm wrap-anywhere ${selected ? "border-accent bg-accent-soft" : "border-border bg-surface"}`}>
      <div className="flex items-start gap-2">
        <RackCheckbox rack={rack} controls={controls} />
        <div className="min-w-0 flex-1"><RackName rack={rack} controls={controls} /></div>
        <RackStatus status={rack.status} />
      </div>
      <dl className="grid grid-cols-2 gap-2 border-y border-border py-3 text-xs [&_dt]:mb-1 [&_dt]:text-muted">
        <div>
          <dt>Indexed pages</dt>
          <dd className="tabular-nums">{rack.pagesIndexed ?? "—"}</dd>
        </div>
        <div><dt>Limits &amp; usage</dt><dd><RackLimits rack={rack} /></dd></div>
        {rack.lastCrawledAt && (
          <div className="col-span-2"><dt>Last crawl</dt><dd><LastCrawl date={rack.lastCrawledAt} /></dd></div>
        )}
      </dl>
      <CrawlFeedback state={controls.crawls[rack.id]} />
      <RackActions rack={rack} controls={controls} />
    </article>
  );
}
