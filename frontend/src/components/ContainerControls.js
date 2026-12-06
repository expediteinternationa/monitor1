import { useState } from "react";
import { Play, RotateCw, Square } from "lucide-react";
import { api } from "../lib/api";

const controls = [
  { action: "start", label: "Start", Icon: Play },
  { action: "restart", label: "Restart", Icon: RotateCw },
  { action: "stop", label: "Stop", Icon: Square },
];

export function ContainerControls({ container, onAction }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function run(action) {
    if (container.source_id?.startsWith("agent-") && ["stop", "restart"].includes(action)) {
      const verb = action === "stop" ? "stop" : "restart";
      if (!window.confirm(`${verb[0].toUpperCase()}${verb.slice(1)} production container "${container.name}" on ${container.source_name}? This can interrupt service.`)) return;
    }
    setBusy(action);
    setError("");
    try {
      await api.post(`/containers/${encodeURIComponent(container.key)}/action`, { action });
      onAction?.();
    } catch (e) {
      setError(e.response?.data?.detail || e.message || "Container action failed");
    } finally {
      setBusy("");
    }
  }

  const running = container.state === "running";
  const managed = container.source_id !== "self" && !container.read_only &&
    (!container.source_id?.startsWith("agent-") || container.source_online);
  return <div>
    <div className="flex items-center gap-1">
      {controls.map(({ action, label, Icon }) => {
        const disabled = !managed || busy !== "" || (running && action === "start") || (!running && action === "stop");
        return <button key={action} type="button" disabled={disabled} onClick={(event) => { event.stopPropagation(); run(action); }}
          title={`${label} container`} aria-label={`${label} ${container.name}`}
          className="rounded-md border border-[#303747] bg-[#171b22] p-2 text-slate-400 transition hover:border-cyan-500/40 hover:text-cyan-300 disabled:cursor-not-allowed disabled:opacity-35">
          <Icon size={14} className={busy === action ? "animate-spin" : ""} />
        </button>;
      })}
    </div>
    {error && <p className="mt-1 max-w-48 text-[11px] text-rose-300">{error}</p>}
  </div>;
}
