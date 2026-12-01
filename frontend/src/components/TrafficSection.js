import { Radio } from "lucide-react";
import { usePoll } from "../lib/api";

export function TrafficSection() {
  const [pages] = usePoll("/traffic/pages", 5000);
  const [sessions] = usePoll("/traffic/sessions", 5000);
  const pageRows = Array.isArray(pages) ? pages : [];
  const visitorRows = Array.isArray(sessions) ? sessions : [];

  return <div className="space-y-5">
    <section className="panel overflow-hidden">
      <div className="border-b border-[#232834] px-5 py-4"><h2 className="font-display text-xl font-semibold text-slate-100">Webpage visitors</h2><p className="mt-1 text-xs text-slate-500">Live and recent visitor counts for each webpage</p></div>
      <div className="overflow-x-auto"><table className="w-full min-w-[900px] text-left text-sm" data-testid="webpages-table">
        <thead className="bg-[#0d1015] font-mono text-[10px] uppercase tracking-widest text-slate-500"><tr>{["Webpage", "Container", "Active sessions", "Live visitors", "Signed in", "24h views", "Unique visitors"].map((h) => <th key={h} className="px-5 py-3 font-medium">{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-[#1a1f29]">{pageRows.map((page, index) => <tr key={`${page.site}-${page.page}-${index}`} className="hover:bg-white/[0.02]">
          <td className="px-5 py-3"><p className="max-w-[360px] truncate text-slate-200">{page.title || page.page || "/"}</p><p className="mt-1 max-w-[360px] truncate font-mono text-[10px] text-slate-500">{page.site}{page.page}</p></td>
          <td className="px-5 py-3 font-mono text-xs text-slate-400">{page.container || "—"}</td><td className="px-5 py-3 font-mono text-xs font-medium text-emerald-300">{page.active_sessions || 0}</td><td className="px-5 py-3"><span className="rounded-full bg-emerald-500/10 px-2 py-1 font-mono text-xs text-emerald-300" data-testid="page-visitor-count-badge">{page.live || 0}</span></td><td className="px-5 py-3 font-mono text-xs text-slate-300">{page.logged_in || 0}</td><td className="px-5 py-3 font-mono text-xs text-slate-300">{page.views || 0}</td><td className="px-5 py-3 font-mono text-xs text-slate-300">{page.visitors || 0}</td>
        </tr>)}{!pageRows.length && <tr><td colSpan="7" className="px-5 py-10 text-center text-sm text-slate-500">No page activity received yet.</td></tr>}</tbody>
      </table></div>
    </section>
    <section className="panel overflow-hidden">
      <div className="border-b border-[#232834] px-5 py-4"><div className="flex items-center gap-2"><Radio size={16} className="text-cyan-300" /><h2 className="font-display text-xl font-semibold text-slate-100">Live visitor stream</h2></div><p className="mt-1 text-xs text-slate-500">Currently active tracking sessions</p></div>
      <div className="overflow-x-auto"><table className="w-full min-w-[760px] text-left text-sm" data-testid="live-visitors-feed-table">
        <thead className="bg-[#0d1015] font-mono text-[10px] uppercase tracking-widest text-slate-500"><tr>{["Visitor", "Current webpage", "Browser / OS", "Referrer", "Last seen"].map((h) => <th key={h} className="px-5 py-3 font-medium">{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-[#1a1f29]">{visitorRows.map((visitor) => <tr key={visitor.session_id} className="hover:bg-white/[0.02]">
          <td className="px-5 py-3"><p className="text-slate-200">{visitor.user || "Anonymous"}</p><p className="mt-1 font-mono text-[10px] text-slate-500">{visitor.visitor_id || visitor.session_id?.slice(0, 10)}</p></td><td className="max-w-[260px] truncate px-5 py-3 font-mono text-xs text-slate-300">{visitor.site}{visitor.page || "/"}</td><td className="px-5 py-3 text-xs text-slate-400">{[visitor.browser, visitor.os].filter(Boolean).join(" · ") || "Unknown"}</td><td className="max-w-[180px] truncate px-5 py-3 text-xs text-slate-500">{visitor.referrer || "Direct"}</td><td className="px-5 py-3 font-mono text-xs text-slate-400">{visitor.last_seen ? new Date(visitor.last_seen).toLocaleTimeString() : "—"}</td>
        </tr>)}{!visitorRows.length && <tr><td colSpan="5" className="px-5 py-10 text-center text-sm text-slate-500">Waiting for active visitor sessions…</td></tr>}</tbody>
      </table></div>
    </section>
  </div>;
}
