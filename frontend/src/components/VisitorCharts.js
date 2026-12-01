import { useMemo, useState } from "react";
import { Activity, Globe2, Users } from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { usePoll } from "../lib/api";

const pageKeyFor = (item) => JSON.stringify([item.site, item.page]);
const EMPTY_PAGES = [];

export function VisitorCharts() {
  const [hours, setHours] = useState(24);
  const [pageKey, setPageKey] = useState("");
  const [pages] = usePoll("/traffic/pages", 15000);
  const availablePages = Array.isArray(pages) ? pages : EMPTY_PAGES;
  const activeSiteRows = useMemo(() => {
    const sites = new Map();
    for (const page of availablePages) {
      const activeSessions = Number(page.active_sessions) || 0;
      if (activeSessions <= 0) continue;
      const site = sites.get(page.site) || { site: page.site, active_sessions: 0, pages: [] };
      site.active_sessions += activeSessions;
      site.pages.push({ ...page, active_sessions: activeSessions });
      sites.set(page.site, site);
    }
    return Array.from(sites.values()).sort((left, right) => right.active_sessions - left.active_sessions);
  }, [availablePages]);
  const selectedPage = availablePages.find((item) => pageKeyFor(item) === pageKey);
  const [history] = usePoll(
    "/traffic/history",
    15000,
    selectedPage ? { hours, site: selectedPage.site, page: selectedPage.page } : { hours },
  );
  const points = useMemo(() => Array.isArray(history) ? history : [], [history]);
  return <div className="space-y-5">
    <section className="panel p-5" data-testid="active-sites-overview">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div><div className="flex items-center gap-2"><Globe2 size={16} className="text-emerald-300" /><h2 className="font-display text-xl font-semibold text-slate-100">Active sites</h2></div><p className="mt-1 text-xs text-slate-500">Active sessions grouped by site and webpage</p></div>
        <span className="rounded-full border border-emerald-500/20 bg-emerald-500/10 px-3 py-1.5 font-mono text-xs text-emerald-300" data-testid="active-site-count">{activeSiteRows.length} active {activeSiteRows.length === 1 ? "site" : "sites"}</span>
      </div>
      {activeSiteRows.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {activeSiteRows.map((site) => <article key={site.site} className="rounded-xl border border-[#eadfce] bg-[#fffdfa] p-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0"><p className="truncate font-mono text-sm font-medium text-stone-800">{site.site}</p><p className="mt-1 flex items-center gap-1.5 text-xs text-stone-500"><Activity size={13} className="text-emerald-600" />{site.active_sessions} active {site.active_sessions === 1 ? "session" : "sessions"}</p></div>
            <span className="shrink-0 rounded-full bg-amber-50 px-2 py-1 font-mono text-[10px] text-amber-800">{site.pages.length} {site.pages.length === 1 ? "page" : "pages"}</span>
          </div>
          <div className="mt-4 space-y-2 border-t border-[#f0e7dc] pt-3">
            {site.pages.map((page) => <div key={pageKeyFor(page)} className="flex items-center justify-between gap-3 text-xs">
              <span className="min-w-0 truncate font-mono text-stone-600" title={`${site.site}${page.page}`}>{page.page || "/"}</span>
              <span className="shrink-0 font-mono font-medium text-emerald-700">{page.active_sessions}</span>
            </div>)}
          </div>
        </article>)}
      </div> : <p className="rounded-lg border border-dashed border-[#eadfce] px-4 py-8 text-center text-sm text-stone-500">No monitored sites have active sessions right now.</p>}
    </section>
    <section className="panel p-5" data-testid="visitor-history-chart">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div><div className="flex items-center gap-2"><Globe2 size={16} className="text-emerald-300" /><h2 className="font-display text-xl font-semibold text-slate-100">Visitor activity</h2></div><p className="mt-1 text-xs text-slate-500">Pageviews and distinct visitors by hour</p></div>
        <div className="flex flex-wrap gap-2">
          <label className="sr-only" htmlFor="visitor-chart-page">Webpage</label>
          <select id="visitor-chart-page" aria-label="Filter visitor chart by webpage" value={pageKey} onChange={(e) => setPageKey(e.target.value)} className="max-w-[360px] rounded-lg border border-[#232834] bg-[#0d1015] px-3 py-2 text-xs text-slate-300">
            <option value="">All webpages</option>
            {availablePages.map((item) => <option key={pageKeyFor(item)} value={pageKeyFor(item)}>{item.site}{item.page}</option>)}
          </select>
          <select aria-label="Visitor chart time range" value={hours} onChange={(e) => setHours(Number(e.target.value))} className="rounded-lg border border-[#232834] bg-[#0d1015] px-3 py-2 text-xs text-slate-300">{[24, 48, 72, 168].map((n) => <option key={n} value={n}>{n === 168 ? "7 days" : `${n} hours`}</option>)}</select>
        </div>
      </div>
      <div className="h-64">
        {points.length ? <ResponsiveContainer width="100%" height="100%"><BarChart data={points} margin={{ left: -20, right: 8, top: 8 }}>
          <CartesianGrid stroke="#eadfce" strokeDasharray="3 5" vertical={false} /><XAxis dataKey="ts" tickFormatter={(value) => new Date(value).toLocaleTimeString([], { hour: "2-digit" })} tick={{ fill: "#7a6b5b", fontSize: 10 }} axisLine={false} tickLine={false} minTickGap={24} /><YAxis tick={{ fill: "#7a6b5b", fontSize: 10 }} axisLine={false} tickLine={false} /><Tooltip labelFormatter={(value) => new Date(value).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })} contentStyle={{ background: "#fffdfa", border: "1px solid #eadfce", borderRadius: 8, color: "#40352b" }} /><Bar dataKey="views" name="Pageviews" fill="#059669" radius={[3, 3, 0, 0]} /><Bar dataKey="visitors" name="Visitors" fill="#d97706" radius={[3, 3, 0, 0]} />
        </BarChart></ResponsiveContainer> : <div className="flex h-full flex-col items-center justify-center gap-2 text-sm text-slate-500"><Users size={22} className="text-slate-600" />No visitor history yet</div>}
      </div>
    </section>
    <section className="panel overflow-hidden" data-testid="page-visitors-overview">
      <div className="border-b border-[#232834] px-5 py-4"><h2 className="font-display text-xl font-semibold text-slate-100">Visitors by webpage</h2><p className="mt-1 text-xs text-slate-500">Live and recent activity for each monitored webpage (dashboard traffic excluded)</p></div>
      <div className="overflow-x-auto"><table className="w-full min-w-[560px] text-left text-sm">
        <thead className="bg-[#0d1015] font-mono text-[10px] uppercase tracking-widest text-slate-500"><tr>{["Webpage", "Active sessions", "Live visitors", "24h visitors", "24h pageviews"].map((heading) => <th key={heading} className="px-5 py-3 font-medium">{heading}</th>)}</tr></thead>
        <tbody className="divide-y divide-[#1a1f29]">
          {availablePages.map((item) => <tr key={pageKeyFor(item)} className="hover:bg-white/[0.02]">
            <td className="px-5 py-3"><button type="button" onClick={() => setPageKey(pageKeyFor(item))} className="max-w-[360px] truncate text-left font-mono text-xs text-cyan-200 hover:text-cyan-100">{item.site}{item.page}</button></td>
            <td className="px-5 py-3 font-mono text-xs font-medium text-emerald-300">{item.active_sessions || 0}</td>
            <td className="px-5 py-3 font-mono text-xs text-emerald-300">{item.live}</td>
            <td className="px-5 py-3 font-mono text-xs text-slate-300">{item.visitors}</td>
            <td className="px-5 py-3 font-mono text-xs text-slate-300">{item.views}</td>
          </tr>)}
          {!availablePages.length && <tr><td colSpan="5" className="px-5 py-8 text-center text-sm text-slate-500">No monitored webpage activity yet.</td></tr>}
        </tbody>
      </table></div>
    </section>
  </div>;
}
