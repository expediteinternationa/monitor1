import { useEffect, useMemo, useState } from "react";
import { Activity } from "lucide-react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { usePoll } from "../lib/api";

const windows = [{ label: "15m", value: 15 }, { label: "1h", value: 60 }, { label: "6h", value: 360 }, { label: "24h", value: 1440 }];

export function ServerLoadChart({ sources }) {
  const [minutes, setMinutes] = useState(60);
  const [selectedSourceId, setSelectedSourceId] = useState("");
  const telemetrySources = useMemo(
    () => (Array.isArray(sources) ? sources : []),
    [sources],
  );
  useEffect(() => {
    if (!telemetrySources.some((source) => source.id === selectedSourceId)) {
      setSelectedSourceId(telemetrySources[0]?.id || "");
    }
  }, [telemetrySources, selectedSourceId]);
  const source = telemetrySources.find((item) => item.id === selectedSourceId) || telemetrySources[0];
  const [history] = usePoll("/hosts/history", 15000, source ? { source_id: source.id, minutes } : {});
  const points = useMemo(() => (Array.isArray(history) ? history : []).map((row) => ({
    ...row,
    time: row.ts ? new Date(row.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "",
  })), [history]);

  return <section className="panel p-5">
    <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div><div className="flex items-center gap-2"><Activity size={16} className="text-cyan-300" /><h2 className="font-display text-xl font-semibold text-slate-100">Host telemetry</h2></div><p className="mt-1 text-xs text-slate-500">{source?.name || "No online host"} · CPU and memory utilization</p></div>
      <div className="flex flex-wrap items-center gap-2">
        {telemetrySources.length > 1 && <select aria-label="Telemetry host" value={source?.id || ""} onChange={(event) => setSelectedSourceId(event.target.value)} className="rounded-lg border border-[#232834] bg-[#0d1015] px-2.5 py-1.5 text-xs text-slate-300">{telemetrySources.map((item) => <option key={item.id} value={item.id}>{item.name}{item.online ? "" : " (offline)"}</option>)}</select>}
        <div className="flex rounded-lg border border-[#232834] bg-[#0d1015] p-1">{windows.map((w) => <button key={w.value} onClick={() => setMinutes(w.value)} className={`rounded px-2.5 py-1 text-xs ${minutes === w.value ? "bg-cyan-400/10 text-cyan-300" : "text-slate-500 hover:text-slate-200"}`}>{w.label}</button>)}</div>
      </div>
    </div>
    <div className="h-64">
      {points.length ? <ResponsiveContainer width="100%" height="100%"><AreaChart data={points} margin={{ left: -20, right: 8, top: 8 }}>
        <defs><linearGradient id="cpuFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#d97706" stopOpacity={0.24} /><stop offset="95%" stopColor="#d97706" stopOpacity={0} /></linearGradient><linearGradient id="memFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#a78b7a" stopOpacity={0.18} /><stop offset="95%" stopColor="#a78b7a" stopOpacity={0} /></linearGradient></defs>
        <CartesianGrid stroke="#eadfce" strokeDasharray="3 5" vertical={false} /><XAxis dataKey="time" tick={{ fill: "#7a6b5b", fontSize: 10 }} axisLine={false} tickLine={false} minTickGap={30} /><YAxis domain={[0, 100]} tick={{ fill: "#7a6b5b", fontSize: 10 }} axisLine={false} tickLine={false} tickFormatter={(v) => `${v}%`} /><Tooltip contentStyle={{ background: "#fffdfa", border: "1px solid #eadfce", borderRadius: 8, color: "#40352b" }} /><Area type="monotone" dataKey="cpu" name="CPU" stroke="#c2410c" fill="url(#cpuFill)" strokeWidth={2} dot={false} /><Area type="monotone" dataKey="mem_pct" name="Memory" stroke="#8b6f5c" fill="url(#memFill)" strokeWidth={2} dot={false} />
      </AreaChart></ResponsiveContainer> : <div className="flex h-full flex-col items-center justify-center gap-2 text-sm text-slate-500"><Activity size={22} className="text-slate-600" />Waiting for host metrics</div>}
    </div>
    <div className="mt-3 flex gap-5 text-xs text-slate-500"><span className="flex items-center gap-2"><i className="h-2 w-2 rounded-full bg-cyan-400" />CPU</span><span className="flex items-center gap-2"><i className="h-2 w-2 rounded-full bg-violet-400" />Memory</span></div>
  </section>;
}
