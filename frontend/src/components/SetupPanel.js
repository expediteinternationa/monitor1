import { useEffect, useMemo, useState } from "react";
import { Check, Copy, ExternalLink, Plus, Server, Terminal, Trash2 } from "lucide-react";
import { BACKEND_URL, api } from "../lib/api";
import { RemoteMonitoringSetup } from "./RemoteMonitoringSetup";

function CodeBlock({ value, testId }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(value); setCopied(true); window.setTimeout(() => setCopied(false), 1800); }
    catch (e) { console.error("Could not copy integration snippet", e); }
  }
  return <div className="relative rounded-lg border border-[#232834] bg-[#080a0d] p-4 pr-16">
    <pre className="overflow-x-auto whitespace-pre-wrap break-all font-mono text-xs leading-5 text-amber-200/90" data-testid={testId}>{value}</pre>
    <button onClick={copy} className="absolute right-3 top-3 flex items-center gap-1.5 rounded-md border border-[#303747] bg-[#11141a] px-2 py-1.5 text-[11px] text-slate-400 hover:text-cyan-300" data-testid={testId.includes("agent") ? "btn-copy-agent-script" : "btn-copy-tracking-snippet"}>{copied ? <Check size={12} /> : <Copy size={12} />}{copied ? "Copied" : "Copy"}</button>
  </div>;
}

export function SetupPanel({ sources, onChange }) {
  const [settings, setSettings] = useState(null);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("unix:///var/run/docker.sock");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const rows = Array.isArray(sources) ? sources : [];

  useEffect(() => { api.get("/settings").then(({ data }) => setSettings(data)).catch((e) => setError(e.response?.data?.detail || "Unable to load setup settings.")); }, []);

  const agentScript = useMemo(() => `${BACKEND_URL}/api/agent/script.py?token=${encodeURIComponent(settings?.agent_token || "YOUR_AGENT_TOKEN")}`, [settings]);
  const trackingBaseUrl = BACKEND_URL || window.location.origin;
  const trackingSnippet = `<script async src="${trackingBaseUrl}/api/t.js"></script>`;

  if (settings?.mode === "file-backed") {
    return <div className="space-y-5">
      <RemoteMonitoringSetup />
      <section className="panel space-y-3 p-5">
        <h2 className="font-display text-xl font-semibold text-slate-100">File-backed monitoring</h2>
        <p className="text-sm text-slate-500">Docker telemetry refreshes every 5 seconds. Visitor sessions, pageviews, alert settings, and recent metrics are stored locally under <code>./data</code>.</p>
        <p className="text-sm text-slate-500">Add this snippet to each website you want to track. It reports hostname, page path, active sessions, and visitor counts; query strings are omitted. Each site appears after its first visit. The dashboard URL must be reachable from visitors' browsers; the default localhost URL is for local testing only.</p>
        <CodeBlock value={trackingSnippet} testId="tracking-snippet-code-block" />
        <p className="text-xs text-slate-500">Container actions remain disabled because Docker access is read-only.</p>
        {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      </section>
    </div>;
  }

  async function addSource(event) {
    event.preventDefault(); setBusy(true); setError(""); setMessage("");
    try { await api.post("/sources/direct", { name: name.trim(), url: url.trim() }); setName(""); setMessage("Docker source added."); onChange?.(); }
    catch (e) { setError(e.response?.data?.detail || "Unable to add Docker source."); }
    finally { setBusy(false); }
  }
  async function testSource() {
    setBusy(true); setError(""); setMessage("");
    try { const { data } = await api.post("/sources/test", { name: name.trim() || "Docker host", url: url.trim() }); setMessage(`Connection successful · ${data.containers} containers found.`); }
    catch (e) { setError(e.response?.data?.detail || "Docker connection test failed."); }
    finally { setBusy(false); }
  }
  async function removeSource(source) {
    if (!window.confirm(`Remove ${source.name} and its collected container data?`)) return;
    setBusy(true); setError("");
    try { await api.delete(`/sources/${encodeURIComponent(source.id)}`); setMessage(`${source.name} removed.`); onChange?.(); }
    catch (e) { setError(e.response?.data?.detail || "Unable to remove source."); }
    finally { setBusy(false); }
  }

  return <div className="space-y-5">
    <div className="panel p-5"><div className="mb-5 flex items-center gap-3"><div className="rounded-lg bg-cyan-400/10 p-2 text-cyan-300"><Terminal size={19} /></div><div><h2 className="font-display text-2xl font-semibold text-slate-100">Connect your infrastructure</h2><p className="mt-1 text-sm text-slate-500">Choose an agent-based or direct Docker integration.</p></div></div>
      <div className="grid gap-5 lg:grid-cols-2"><div className="space-y-3"><h3 className="text-sm font-medium text-slate-200">Server agent</h3><p className="text-xs leading-5 text-slate-500">Run this command on a Linux host with Docker access. Keep the token private.</p><CodeBlock value={`curl -fsSL "${agentScript}" -o expedite-international-agent.py && python3 expedite-international-agent.py`} testId="agent-script-code-block" /></div>
        <div className="space-y-3"><h3 className="text-sm font-medium text-slate-200">Web tracking snippet</h3><p className="text-xs leading-5 text-slate-500">Add to each monitored website. Its hostname and page path are detected automatically and appear after the first visit.</p><CodeBlock value={trackingSnippet} testId="tracking-snippet-code-block" /></div>
      </div>
    </div>
    <div className="grid gap-5 xl:grid-cols-[1.05fr_0.95fr]">
      <section className="panel p-5"><div className="mb-4 flex items-center gap-2"><Server size={16} className="text-cyan-300" /><h2 className="font-display text-xl font-semibold text-slate-100">Direct Docker connection</h2></div>
        <form onSubmit={addSource} className="space-y-3" data-testid="docker-direct-api-form">
          <label className="block text-xs text-slate-400">Display name<input value={name} onChange={(e) => setName(e.target.value)} required placeholder="Production host" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200 outline-none focus:border-cyan-500/50" /></label>
          <label className="block text-xs text-slate-400">Docker socket or API URL<input id="docker-host-url" data-testid="input-docker-host-url" value={url} onChange={(e) => setUrl(e.target.value)} required placeholder="unix:///var/run/docker.sock" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 font-mono text-xs text-slate-200 outline-none focus:border-cyan-500/50" /></label>
          <div className="flex flex-wrap gap-2"><button type="button" onClick={testSource} disabled={busy} data-testid="btn-test-docker-connection" className="flex items-center gap-2 rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-3 py-2 text-xs font-medium text-cyan-300 transition hover:bg-cyan-500/20 disabled:opacity-50"><ExternalLink size={14} />Test connection</button><button type="submit" disabled={busy} className="flex items-center gap-2 rounded-lg bg-cyan-400 px-3 py-2 text-xs font-semibold text-slate-950 transition hover:bg-cyan-300 disabled:opacity-50"><Plus size={14} />Add source</button></div>
        </form>
        {message && <p role="status" className="mt-3 text-xs text-emerald-300">{message}</p>}{error && <p role="alert" className="mt-3 text-xs text-rose-300">{error}</p>}
      </section>
      <section className="panel p-5"><div className="mb-4 flex items-center justify-between"><div><h2 className="font-display text-xl font-semibold text-slate-100">Configured sources</h2><p className="mt-1 text-xs text-slate-500">{rows.length} connected integrations</p></div><Server size={17} className="text-slate-500" /></div>
        <div className="space-y-2">{rows.map((source) => <div key={source.id} className="flex items-center justify-between rounded-lg border border-[#232834] bg-[#0d1015] px-3 py-3"><div className="min-w-0"><p className="truncate text-sm text-slate-200">{source.name}</p><p className="mt-1 font-mono text-[10px] text-slate-500">{source.kind} · {source.online ? "online" : "offline"}</p></div>{source.kind !== "self" && <button onClick={() => removeSource(source)} disabled={busy} aria-label={`Remove ${source.name}`} className="ml-3 rounded-md p-2 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300 disabled:opacity-40"><Trash2 size={14} /></button>}</div>)}
          {!rows.length && <p className="rounded-lg border border-dashed border-[#303747] px-3 py-7 text-center text-xs text-slate-500">No sources configured</p>}</div>
      </section>
    </div>
  </div>;
}
