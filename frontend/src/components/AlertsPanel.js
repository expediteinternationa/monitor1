import { useEffect, useState } from "react";
import { BellRing, Check, Mail, Save, Send, Trash2 } from "lucide-react";
import { api } from "../lib/api";

const initial = { enabled: false, recipients: [], notify_stopped: true, notify_cpu: true, notify_memory: true, notify_source_offline: true, notify_vm_offline: true, notify_website_down: true, notify_tls_expiry: true, notify_recovery: true, cpu_threshold: 80, cpu_minutes: 5, memory_threshold: 85, memory_minutes: 5, source_offline_minutes: 1, website_down_checks: 2, tls_expiry_days: 30 };

export function AlertsPanel() {
  const [settings, setSettings] = useState(initial);
  const [alerts, setAlerts] = useState([]);
  const [profiles, setProfiles] = useState([]);
  const [recipients, setRecipients] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    const [config, history] = await Promise.all([api.get("/alerts/settings"), api.get("/alerts")]);
    const savedProfiles = Array.isArray(config.data.profiles) ? config.data.profiles : [];
    const { profiles: _profiles, ...savedSettings } = config.data;
    setSettings({ ...initial, ...savedSettings, enabled: savedProfiles.length > 0 });
    setProfiles(savedProfiles);
    setRecipients((config.data.recipients || []).join(", "));
    setAlerts(Array.isArray(history.data) ? history.data : []);
  }
  useEffect(() => {
    load().catch((e) => setError(e.response?.data?.detail || "Unable to load alert settings."));
    const timer = window.setInterval(() => {
      api.get("/alerts")
        .then(({ data }) => setAlerts(Array.isArray(data) ? data : []))
        .catch((e) => setError(e.response?.data?.detail || "Unable to refresh alert activity."));
    }, 15_000);
    return () => window.clearInterval(timer);
  }, []);

  function update(key, value) { setSettings((current) => ({ ...current, [key]: value })); }
  async function save(event) {
    event.preventDefault(); setBusy(true); setError(""); setMessage("");
    try {
      const { data } = await api.put("/alerts/settings", {
        ...settings,
        enabled: true,
        recipients: recipients.split(",").map((value) => value.trim()).filter(Boolean),
      });
      const savedProfiles = Array.isArray(data.profiles) ? data.profiles : [];
      const { profiles: _profiles, created_profile: createdProfile, ...savedSettings } = data;
      setSettings({ ...initial, ...savedSettings, enabled: savedProfiles.length > 0 });
      setProfiles(savedProfiles);
      setRecipients((data.recipients || []).join(", "));
      setMessage(`${createdProfile ? `Alert ${createdProfile.number}` : "Alert"} set and active.`);
    } catch (e) { setError(e.response?.data?.detail || "Unable to save alert settings."); }
    finally { setBusy(false); }
  }
  async function removeProfile(profile) {
    if (!window.confirm(`Delete Alert ${profile.number}? Recent alert activity will be kept.`)) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const { data } = await api.delete(`/alerts/settings/${encodeURIComponent(profile.id)}`);
      const savedProfiles = Array.isArray(data.profiles) ? data.profiles : [];
      const { profiles: _profiles, ...savedSettings } = data;
      setSettings({ ...initial, ...savedSettings, enabled: savedProfiles.length > 0 });
      setProfiles(savedProfiles);
      setRecipients((data.recipients || []).join(", "));
      setMessage(`Alert ${profile.number} deleted. Recent alert activity was kept.`);
    } catch (e) { setError(e.response?.data?.detail || "Unable to delete alert configuration."); }
    finally { setBusy(false); }
  }
  async function test() {
    setBusy(true); setError(""); setMessage("");
    try {
      const currentRecipients = recipients.split(",").map((value) => value.trim()).filter(Boolean);
      const { data } = await api.post("/alerts/test", { recipients: currentRecipients });
      setMessage(`Test alert sent to ${(data.sent_to || []).join(", ")}.`);
    }
    catch (e) { setError(e.response?.data?.detail || "Test alert could not be sent."); }
    finally { setBusy(false); }
  }

  const toggle = (key, label) => <label key={key} className="flex cursor-pointer items-center justify-between gap-4 rounded-lg border border-[#232834] bg-[#0d1015] px-3 py-3 text-sm text-slate-300">{label}<input type="checkbox" checked={Boolean(settings[key])} onChange={(e) => update(key, e.target.checked)} className="h-4 w-4 accent-cyan-400" /></label>;
  return <div className="grid gap-5 xl:grid-cols-[0.9fr_1.1fr]">
    <section className="panel p-5"><div className="mb-5 flex items-center gap-3"><div className="rounded-lg bg-amber-400/10 p-2 text-amber-300"><BellRing size={18} /></div><div><h2 className="font-display text-2xl font-semibold text-slate-100">Alert configuration</h2><p className="mt-1 text-xs text-slate-500">Email notifications for fleet events</p></div></div>
      <form onSubmit={save} className="space-y-3">
        <p role="status" className={`text-xs ${profiles.length ? "text-emerald-300" : "text-amber-300"}`}>
          {profiles.length ? `${profiles.length} active alert${profiles.length === 1 ? "" : "s"}. Set another to add a separate rule.` : "No active alerts. Set an alert to activate email notifications."}
        </p>
        <label className="block text-xs text-slate-400">Recipient emails<input value={recipients} onChange={(e) => setRecipients(e.target.value)} required placeholder="ops@example.com, admin@example.com" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200 outline-none focus:border-cyan-500/50" /></label>
        <div className="grid gap-2 sm:grid-cols-2">
          {toggle("notify_stopped", "Container stopped")}
          {toggle("notify_cpu", "High VM CPU")}
          {toggle("notify_memory", "High VM memory")}
          {toggle("notify_source_offline", "Fleet source offline")}
          {toggle("notify_vm_offline", "GCP VM offline")}
          {toggle("notify_website_down", "Website down")}
          {toggle("notify_tls_expiry", "TLS expiry")}
          {toggle("notify_recovery", "Recovery events")}
        </div>
        <div className="grid grid-cols-2 gap-3"><label className="text-xs text-slate-400">CPU threshold (%)<input type="number" min="1" max="1000" value={settings.cpu_threshold} onChange={(e) => update("cpu_threshold", Number(e.target.value))} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2 text-sm text-slate-200" /></label><label className="text-xs text-slate-400">CPU duration (minutes)<input type="number" min="1" max="120" value={settings.cpu_minutes} onChange={(e) => update("cpu_minutes", Number(e.target.value))} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2 text-sm text-slate-200" /></label></div>
        <div className="grid grid-cols-2 gap-3"><label className="text-xs text-slate-400">Memory threshold (%)<input type="number" min="1" max="100" value={settings.memory_threshold} onChange={(e) => update("memory_threshold", Number(e.target.value))} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2 text-sm text-slate-200" /></label><label className="text-xs text-slate-400">Memory duration (minutes)<input type="number" min="1" max="120" value={settings.memory_minutes} onChange={(e) => update("memory_minutes", Number(e.target.value))} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2 text-sm text-slate-200" /></label></div>
        <div className="grid grid-cols-2 gap-3">
          <label className="text-xs text-slate-400">Source offline after (minutes)<input type="number" min="1" max="1440" value={settings.source_offline_minutes} onChange={(e) => update("source_offline_minutes", Number(e.target.value))} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2 text-sm text-slate-200" /></label>
          <label className="text-xs text-slate-400">Website failed checks<input type="number" min="1" max="10" value={settings.website_down_checks} onChange={(e) => update("website_down_checks", Number(e.target.value))} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2 text-sm text-slate-200" /></label>
          <label className="text-xs text-slate-400">TLS expiry warning (days)<input type="number" min="1" max="365" value={settings.tls_expiry_days} onChange={(e) => update("tls_expiry_days", Number(e.target.value))} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2 text-sm text-slate-200" /></label>
        </div>
        <div className="flex flex-wrap gap-2 pt-2">
          <button disabled={busy} className="flex items-center gap-2 rounded-lg bg-cyan-400 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-300 disabled:opacity-50"><Save size={14} />Set alerts</button>
          <button type="button" onClick={test} disabled={busy || !settings.smtp_configured} title={settings.smtp_configured ? "Send a test email" : "SMTP is not configured"} className="flex items-center gap-2 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300 disabled:opacity-45"><Send size={14} />Send test</button>
        </div>
        {!settings.smtp_configured && <p className="flex items-center gap-2 text-xs text-amber-300"><Mail size={13} />SMTP credentials are not configured on the server.</p>}
        {message && <p role="status" className="flex items-center gap-1.5 text-xs text-emerald-300"><Check size={13} />{message}</p>}{error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      </form>
      {profiles.length > 0 && <div className="mt-5 space-y-2 border-t border-[#232834] pt-4">
        <h3 className="text-sm font-semibold text-slate-200">Active alerts</h3>
        {profiles.map((profile) => {
          const conditions = [
            profile.notify_stopped && "Container stopped",
            profile.notify_cpu && `High CPU ≥ ${profile.cpu_threshold}%`,
            profile.notify_memory && `High memory ≥ ${profile.memory_threshold}%`,
            profile.notify_source_offline && "Fleet source offline",
            profile.notify_vm_offline && "GCP VM offline",
            profile.notify_website_down && "Website down",
            profile.notify_tls_expiry && `TLS expiry ≤ ${profile.tls_expiry_days} days`,
          ].filter(Boolean);
          return <article key={profile.id} className="rounded-lg border border-[#303747] bg-[#0d1015] p-3">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-sm font-medium text-emerald-300">Alert {profile.number} · Active</p>
                <p className="mt-1 break-all text-xs text-slate-400">{profile.recipients.join(", ")}</p>
                <p className="mt-1 text-xs text-slate-500">{conditions.length ? conditions.join(" · ") : "No event types selected"}</p>
              </div>
              <button type="button" onClick={() => removeProfile(profile)} disabled={busy} aria-label={`Delete alert ${profile.number}`} className="rounded-md p-2 text-rose-300 hover:bg-rose-500/10 disabled:opacity-50"><Trash2 size={14} /></button>
            </div>
          </article>;
        })}
      </div>}
    </section>
    <section className="panel overflow-hidden"><div className="border-b border-[#232834] px-5 py-4"><h2 className="font-display text-xl font-semibold text-slate-100">Recent alert activity</h2><p className="mt-1 text-xs text-slate-500">Most recent events from monitored hosts</p></div>
      <div className="max-h-[560px] overflow-auto divide-y divide-[#1a1f29]">{alerts.map((alert) => {
        const recovered = /recovered/i.test(alert.type || "");
        return <article key={alert.id} className="flex items-start justify-between gap-4 px-5 py-4"><div className="min-w-0"><div className="flex flex-wrap items-center gap-2"><span className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${recovered ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-700" : "border-rose-500/25 bg-rose-500/10 text-rose-700"}`}>{recovered ? "Recovered" : "Alert"}</span>{alert.alert_profile_name && <span className="rounded-full border border-cyan-500/25 bg-cyan-500/10 px-2 py-0.5 text-[10px] text-cyan-300">{alert.alert_profile_name}</span>}<p className="text-sm text-slate-200">{alert.message}</p></div><p className="mt-1 text-xs text-slate-500">{alert.container || alert.host || "Host"} · {alert.source}</p><p className="mt-1 font-mono text-[10px] text-slate-600">{alert.ts ? new Date(alert.ts).toLocaleString() : ""}</p>{alert.details && <p className="mt-2 whitespace-pre-line text-xs leading-5 text-cyan-200/80">{alert.details}</p>}{alert.error && <p className="mt-1 text-xs text-rose-400">{alert.error}</p>}</div><span className={`shrink-0 rounded-full border px-2 py-1 text-[10px] ${alert.emailed ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-700" : "border-rose-500/25 bg-rose-500/10 text-rose-700"}`}>{alert.emailed ? "Sent" : "Not sent"}</span></article>;
      })}
        {!alerts.length && <p className="px-5 py-12 text-center text-sm text-slate-500">No alert events have been recorded.</p>}</div>
    </section>
  </div>;
}
