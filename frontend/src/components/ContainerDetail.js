import { useEffect, useState } from "react";
import { Activity, Clipboard, FileText, Info, X } from "lucide-react";
import { api, fmtBytes } from "../lib/api";
import { ContainerControls } from "./ContainerControls";
import { ContainerFiles } from "./ContainerFiles";

export function ContainerDetail({ container, onClose, onRefresh }) {
  const [logs, setLogs] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [view, setView] = useState("details");

  useEffect(() => {
    if (!container) return undefined;
    let active = true;
    api.get(`/containers/${encodeURIComponent(container.key)}/logs`, { params: { tail: 100 } })
      .then(({ data }) => { if (active) setLogs(data.logs || "No recent logs."); })
      .catch((e) => { if (active) setError(e.response?.data?.detail || "Unable to load logs."); });
    return () => { active = false; };
  }, [container]);

  if (!container) return null;
  const memoryLimit = container.mem_limit ? fmtBytes(container.mem_limit) : "—";
  const portHealth = Array.isArray(container.port_health) ? container.port_health : [];
  return <div className="fixed inset-0 z-50 flex justify-end bg-black/65 backdrop-blur-sm" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
    <section role="dialog" aria-modal="true" aria-labelledby="container-detail-title" data-testid="container-detail-modal" className="flex h-full w-full max-w-2xl flex-col border-l border-[#303747] bg-[#0d1015] shadow-2xl">
      <header className="flex items-start justify-between border-b border-[#232834] p-5">
        <div><p className="font-mono text-[10px] uppercase tracking-[0.18em] text-cyan-300">{container.source_name || "Docker host"}</p><h2 id="container-detail-title" className="mt-1 break-all font-display text-2xl font-semibold text-slate-100">{container.name}</h2><p className="mt-1 break-all font-mono text-xs text-slate-500">{container.image || container.id}</p></div>
        <button onClick={onClose} aria-label="Close container details" className="rounded-lg p-2 text-slate-500 hover:bg-white/5 hover:text-white"><X size={18} /></button>
      </header>
      <nav aria-label="Container detail sections" className="flex gap-2 border-b border-[#232834] px-5 py-3">
        <button type="button" onClick={() => setView("details")} className={`flex items-center gap-1.5 rounded-md px-3 py-2 text-xs ${view === "details" ? "bg-cyan-500/10 text-cyan-300" : "text-slate-400 hover:bg-white/5"}`}><Info size={13} />Details</button>
        <button type="button" onClick={() => setView("files")} className={`flex items-center gap-1.5 rounded-md px-3 py-2 text-xs ${view === "files" ? "bg-cyan-500/10 text-cyan-300" : "text-slate-400 hover:bg-white/5"}`}><FileText size={13} />Files</button>
      </nav>
      {view === "files" ? <ContainerFiles container={container} /> : <>
      <div className="grid grid-cols-2 gap-3 p-5 sm:grid-cols-3">
        {[["State", container.state || "unknown"], ["CPU", `${Number(container.cpu || 0).toFixed(1)}%`], ["Memory", `${fmtBytes(container.mem_used || 0)} / ${memoryLimit}`]].map(([label, value]) => <div key={label} className="rounded-lg border border-[#232834] bg-[#11141a] p-3"><p className="font-mono text-[10px] uppercase tracking-wider text-slate-500">{label}</p><p className="mt-1 truncate font-mono text-sm text-slate-200">{value}</p></div>)}
      </div>
      <section className="mx-5 mb-4 rounded-lg border border-[#232834] bg-[#11141a]">
        <div className="border-b border-[#232834] px-4 py-3"><h3 className="text-sm font-medium text-slate-200">Published TCP port health</h3><p className="mt-1 text-[11px] text-slate-500">Listener state and current connections inside the container</p></div>
        <div className="max-h-48 divide-y divide-[#232834] overflow-auto">
          {portHealth.map((port) => <div key={`${port.type}-${port.public}-${port.private}`} className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <div className="flex items-center gap-2"><span className="font-mono text-xs text-slate-200">{port.bind_ip || "*"}:{port.public} → {port.private}/{String(port.type || "tcp").toUpperCase()}</span><span className={`rounded-full px-2 py-0.5 font-mono text-[9px] uppercase ${port.status === "up" ? "bg-emerald-500/10 text-emerald-300" : "bg-rose-500/10 text-rose-300"}`}>{port.status || "unknown"}</span></div>
              <p className="mt-1 truncate font-mono text-[10px] text-slate-500">Container address: {port.local_addresses?.join(", ") || (port.status === "down" ? "No listener" : port.error || "Listener details unavailable")}</p>
            </div>
            <div className="shrink-0 text-left font-mono text-[10px] text-slate-400 sm:text-right">
              <p>{port.connections || 0} active connections · {port.remote_ips || 0} client IPs</p>
              <p className="mt-1 max-w-[220px] truncate text-slate-500">{port.top_ips?.map((client) => `${client.ip} (${client.count})`).join(", ") || "No active clients"}</p>
            </div>
          </div>)}
          {!portHealth.length && <p className="px-4 py-4 text-xs text-slate-500">No published ports to monitor.</p>}
        </div>
      </section>
      <div className="flex items-center justify-between border-y border-[#232834] px-5 py-3"><h3 className="text-sm font-medium text-slate-200">Container actions</h3><ContainerControls container={container} onAction={onRefresh} /></div>
      <div className="flex items-center justify-between px-5 pt-5"><div className="flex items-center gap-2"><Activity size={15} className="text-cyan-300" /><h3 className="text-sm font-medium text-slate-200">Recent logs</h3></div><button onClick={() => navigator.clipboard?.writeText(logs)} className="flex items-center gap-1.5 text-xs text-slate-500 hover:text-cyan-300"><Clipboard size={13} />Copy</button></div>
      <div className="m-5 mt-3 min-h-0 flex-1 overflow-auto rounded-lg border border-[#232834] bg-[#080a0d] p-4">
        {error ? <p className="text-sm text-rose-300">{error}</p> : <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-5 text-slate-400">{logs || "Loading container logs…"}</pre>}
      </div>
      </>}
    </section>
  </div>;
}
