import { Cable, Server, Wifi, WifiOff } from "lucide-react";

export function SourcesStrip({ sources }) {
  const rows = Array.isArray(sources) ? sources : [];
  return (
    <section className="panel p-5">
      <div className="mb-4 flex items-center justify-between">
        <div><h2 className="font-display text-xl font-semibold text-slate-100">Fleet sources</h2><p className="mt-1 text-xs text-slate-500">Telemetry ingestion status</p></div>
        <Cable size={17} className="text-slate-500" />
      </div>
      {rows.length ? <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {rows.map((source) => {
          const Icon = source.online ? Wifi : WifiOff;
          return <div key={source.id} className="flex items-center justify-between rounded-lg border border-[#232834] bg-[#0d1015] px-4 py-3" data-testid={`source-${source.id}`}>
            <div className="flex min-w-0 items-center gap-3"><Server size={16} className="shrink-0 text-slate-500" /><div className="min-w-0"><p className="truncate text-sm font-medium text-slate-200">{source.name}</p><p className="font-mono text-[10px] uppercase tracking-wider text-slate-500">{source.kind || "host"}{source.error ? ` · ${source.error}` : ""}</p></div></div>
            <span className={`ml-3 flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-1 text-xs ${source.online ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-700" : "border-rose-500/25 bg-rose-500/10 text-rose-700"}`}><Icon size={13} />{source.online ? "Online" : "Offline"}</span>
          </div>;
        })}
      </div> : <div className="rounded-lg border border-dashed border-[#2a303d] px-4 py-6 text-center text-sm text-slate-500">No telemetry sources yet. Add a host in Setup to get started.</div>}
    </section>
  );
}
