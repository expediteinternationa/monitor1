import { Activity, Box, Cpu, HardDrive } from "lucide-react";

const metrics = [
  ["containers", "Containers", Box, "text-cyan-300", (d) => `${d?.running ?? 0} running · ${d?.stopped ?? 0} stopped`, "kpi-total-containers"],
  ["cpu", "Host CPU", Cpu, "text-amber-300", () => "Fleet average", "kpi-host-cpu-load", "%"],
  ["mem_pct", "Memory", HardDrive, "text-violet-300", () => "Fleet average", "kpi-memory", "%"],
  ["sources_online", "Connected hosts", Activity, "text-emerald-300", (d) => `${d?.sources ?? 0} configured`, "kpi-connected-hosts"],
];

function MetricCard({ item, overview }) {
  const [key, label, Icon, color, caption, testId, suffix = ""] = item;
  const value = overview?.[key];
  return (
    <article className="panel rise group p-4 transition hover:border-slate-600/80" data-testid={testId}>
      <div className="flex items-center justify-between">
        <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.17em] text-stone-700">{label}</span>
        <Icon size={16} className={`${color} opacity-80`} />
      </div>
      <p className="mt-4 font-mono text-2xl font-semibold tracking-tight text-slate-100">
        {value == null ? "—" : `${value}${suffix}`}
      </p>
      <p className={`mt-1 text-xs text-slate-500 ${key === "containers" ? "font-medium" : ""}`}>{caption(overview)}</p>
    </article>
  );
}

export function KpiStrip({ overview }) {
  return <section className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4" aria-label="Fleet metrics">
    {metrics.map((item) => <MetricCard key={item[0]} item={item} overview={overview} />)}
  </section>;
}
