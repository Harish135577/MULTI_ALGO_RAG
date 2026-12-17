import { Fragment } from "react";
import type { Rack } from "../types";
import {
  CrawlFeedback, LastCrawl, RackActions, RackCheckbox, RackLimits, RackName, RackStatus, type RackControls,
} from "./RackDetails";

export function RackTable({ racks, controls }: { racks: Rack[]; controls: RackControls }) {
  const showDates = racks.some((rack) => rack.lastCrawledAt);
  return (
    <table className="hidden w-full table-fixed text-left text-sm lg:table">
      <thead className="bg-surface-muted text-xs text-secondary [&_th]:py-3 [&_th]:font-medium">
        <tr>
          <th scope="col" className="w-10 rounded-l-lg"><span className="sr-only">Select</span></th>
          <th scope="col">Rack name</th>
          <th scope="col" className="w-24">Status</th>
          <th scope="col" className="w-20">Indexed pages</th>
          <th scope="col" className="w-36">Limits &amp; usage</th>
          {showDates && <th scope="col" className="w-28">Last crawl</th>}
          <th scope="col" className="w-40 rounded-r-lg pr-3 text-right">Actions</th>
        </tr>
      </thead>
      <tbody>
        {racks.map((rack) => {
          const state = controls.crawls[rack.id];
          const selected = controls.selected.has(rack.id);
          return (
            <Fragment key={rack.id}>
              <tr aria-selected={selected} className="border-t border-border hover:bg-surface-muted aria-selected:bg-accent-soft [&_td]:py-4">
                <td className="text-center"><RackCheckbox rack={rack} controls={controls} /></td>
                <th scope="row" className="py-4 pr-3 font-normal"><RackName rack={rack} controls={controls} /></th>
                <td><RackStatus status={rack.status} /></td>
                <td className="tabular-nums">{rack.pagesIndexed ?? "—"}</td>
                <td><RackLimits rack={rack} /></td>
                {showDates && <td><LastCrawl date={rack.lastCrawledAt} /></td>}
                <td><RackActions rack={rack} controls={controls} /></td>
              </tr>
              {state && state.phase !== "crawling" && (
                <tr className={selected ? "bg-accent-soft" : ""}>
                  <td className="pr-3 pb-3 pl-10" colSpan={showDates ? 7 : 6}><CrawlFeedback state={state} /></td>
                </tr>
              )}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}
