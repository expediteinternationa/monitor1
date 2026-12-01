import { useMemo, useState } from "react";
import { Search, Server } from "lucide-react";
import { fmtBytes, fmtRate } from "../lib/api";
import { ContainerControls } from "./ContainerControls";
import { ContainerDetail } from "./ContainerDetail";

const filters = ["running", "stopped"];
const EMPTY_CONTAINERS = [];

function Status({ container }) {
  const state = String(container.state || "unknown").toLowerCase();
  const unhealthy = /unhealthy|dead|exited|error/.test(`${state} ${container.status || ""}`.toLowerCase());
  const healthy = state === "running" && !unhealthy;
  const failed = unhealthy || ["stopped", "paused"].includes(state);
  const color = healthy ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-700" : failed ? "border-rose-500/25 bg-rose-500/10 text-rose-700" : "border-amber-500/25 bg-amber-500/10 text-amber-800";
  const dotColor = healthy ? "bg-emerald-500" : failed ? "bg-rose-500" : "bg-amber-500";
  return <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10px] uppercase tracking-wider ${color}`}><i className={`h-1.5 w-1.5 rounded-full ${dotColor}`} />{container.state || "unknown"}</span>;
}

export function ContainersTable({ containers, onRefresh }) {
  const rows = Array.isArray(containers) ? containers : EMPTY_CONTAINERS;
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("running");
  const [selected, setSelected] = useState(null);
  const counts = useMemo(() => ({
    running: rows.filter((container) => String(container.state || "").toLowerCase() === "running").length,
    stopped: rows.filter((container) => String(container.state || "").toLowerCase() !== "running").length,
  }), [rows]);
  const visible = useMemo(() => rows.filter((c) => {
    const text = `${c.name} ${c.image} ${c.source_name} ${c.ports?.map((p) => `${p.public}:${p.private}`).join(" ")}`.toLowerCase();
    const isRunning = String(c.state || "").toLowerCase() === "running";
    return text.includes(query.toLowerCase()) && (filter === "running" ? isRunning : !isRunning);
  }), [rows, query, filter]);

  return <section className="panel overflow-hidden">
    <div className="flex flex-col gap-4 border-b border-[#232834] p-5 lg:flex-row lg:items-center lg:justify-between">
      <div><div className="flex items-center gap-2"><Server size={17} className="text-cyan-300" /><h2 className="font-display text-2xl font-semibold text-slate-100">Container inventory</h2></div><p className="mt-1 text-xs text-slate-500">Showing {visible.length} {filter} of {rows.length} containers across monitored hosts</p></div>
      <div className="flex flex-col gap-3 sm:flex-row">
        <label className="relative"><Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search name, image, host…" aria-label="Search containers" data-testid="containers-search-input" className="w-full rounded-lg border border-[#303747] bg-[#0d1015] py-2 pl-9 pr-3 text-sm text-slate-200 outline-none placeholder:text-slate-600 focus:border-cyan-500/50 sm:w-64" /></label>
        <div role="tablist" aria-label="Container status" className="flex rounded-lg border border-[#303747] bg-[#0d1015] p-1">
          {filters.map((status) => <button key={status} type="button" role="tab" aria-selected={filter === status} onClick={() => setFilter(status)} data-testid={`containers-${status}-tab`} className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${filter === status ? "bg-amber-100 text-amber-950" : "text-slate-400 hover:text-slate-200"}`}>
            {status[0].toUpperCase() + status.slice(1)} <span className="ml-1 font-mono">{counts[status]}</span>
          </button>)}
        </div>
      </div>
    </div>
    <div className="overflow-x-auto">
      <table className="w-full min-w-[900px] text-left text-sm" data-testid="containers-table">
        <thead className="bg-[#0d1015] font-mono text-[10px] uppercase tracking-[0.14em] text-slate-500"><tr>{["Container", "Status", "CPU", "Memory", "Network I/O", "Host", "Actions"].map((h) => <th key={h} className="px-5 py-3 font-medium">{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-[#1a1f29]">
          {visible.map((c) => <tr key={c.key} onClick={() => setSelected(c)} className="cursor-pointer transition hover:bg-white/[0.025]" data-testid={`container-row-${c.name}`}>
            <td className="px-5 py-4"><div className="max-w-[260px]"><p className="truncate font-medium text-slate-200">{c.name}</p><p className="mt-1 truncate font-mono text-[10px] text-slate-500">{c.image || c.id}</p></div></td>
            <td className="px-5 py-4"><Status container={c} /></td>
            <td className="px-5 py-4 font-mono text-xs text-cyan-200">{Number(c.cpu || 0).toFixed(1)}%</td>
            <td className="px-5 py-4"><p className="font-mono text-xs text-slate-300">{fmtBytes(c.mem_used || 0)}</p><p className="mt-1 text-[10px] text-slate-500">{Number(c.mem_pct || 0).toFixed(1)}% of {fmtBytes(c.mem_limit || 0)}</p></td>
            <td className="px-5 py-4 font-mono text-[10px] text-slate-400"><p>↓ {fmtRate(c.rx_rate || 0)}</p><p className="mt-1">↑ {fmtRate(c.tx_rate || 0)}</p></td>
            <td className="px-5 py-4"><p className="text-xs text-slate-300">{c.source_name || "—"}</p><p className="mt-1 font-mono text-[10px] text-slate-500">{c.ports?.length ? c.ports.map((p) => `${p.public ?? "*"}:${p.private}`).join(", ") : "No published ports"}</p></td>
            <td className="px-5 py-4" onClick={(e) => e.stopPropagation()}><ContainerControls container={c} onAction={onRefresh} /></td>
          </tr>)}
          {!visible.length && <tr><td colSpan="7" className="px-5 py-14 text-center text-sm text-slate-500">{rows.length ? "No containers match your filters." : "Waiting for container telemetry…"}</td></tr>}
        </tbody>
      </table>
    </div>
    <ContainerDetail container={rows.find((container) => container.key === selected?.key) || selected} onClose={() => setSelected(null)} onRefresh={onRefresh} />
  </section>;
}
