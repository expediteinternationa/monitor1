import { Activity, Bell, BellRing, Boxes, ChartNoAxesCombined, LayoutDashboard, Receipt, RefreshCw, Server, Terminal } from "lucide-react";

const tabs = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "infrastructure", label: "Infrastructure", icon: Server },
  { id: "containers", label: "Containers", icon: Boxes },
  { id: "traffic", label: "Traffic", icon: ChartNoAxesCombined },
  { id: "alerts", label: "Alerts", icon: Bell },
  { id: "billing", label: "Website billing", icon: Receipt },
  { id: "domains", label: "Domain renewals", icon: BellRing },
  { id: "setup", label: "Setup", icon: Terminal },
];

export function FleetHeader({ tab, setTab, overview, onRefresh }) {
  const online = overview?.sources_online ?? 0;
  const total = overview?.sources ?? 0;
  const healthColor = online
    ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-700"
    : "border-rose-500/25 bg-rose-500/10 text-rose-700";

  return (
    <header className="sticky top-0 z-30 border-b border-[#232834] bg-[#090B0E]/95 backdrop-blur-xl" data-testid="nav-header">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6 lg:px-8">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-cyan-400/20 bg-cyan-400/10 text-cyan-300">
            <Activity size={21} />
          </div>
          <div>
            <p className="font-display text-xl font-bold tracking-wide text-slate-100">EXPEDITE INTERNATIONAL</p>
            <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-slate-500">Infrastructure monitor</p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <span className={`hidden items-center gap-2 rounded-full border px-3 py-1.5 text-xs sm:flex ${healthColor}`}>
            <span className={`pulse-dot h-1.5 w-1.5 rounded-full ${online ? "bg-emerald-500" : "bg-rose-500"}`} />
            {online ? `${online} / ${total} hosts online` : "Waiting for telemetry"}
          </span>
          <button onClick={onRefresh} className="rounded-lg border border-[#232834] bg-[#11141a] p-2 text-slate-400 transition hover:border-cyan-500/40 hover:text-cyan-300" aria-label="Refresh dashboard" data-testid="btn-refresh-data">
            <RefreshCw size={16} />
          </button>
        </div>
      </div>
      <nav className="mx-auto flex max-w-[1600px] gap-1 overflow-x-auto px-4 sm:px-6 lg:px-8" aria-label="Dashboard sections">
        {tabs.map(({ id, label, icon: Icon }) => (
          <button key={id} onClick={() => setTab(id)} data-testid={`tab-${id}`} aria-current={tab === id ? "page" : undefined}
            className={`flex shrink-0 items-center gap-2 border-b-2 px-3 py-3 text-sm transition ${tab === id ? "border-cyan-400 text-cyan-300" : "border-transparent text-slate-500 hover:text-slate-200"}`}>
            <Icon size={15} />{label}
          </button>
        ))}
      </nav>
    </header>
  );
}
