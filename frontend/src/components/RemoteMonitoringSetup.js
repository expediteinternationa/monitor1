import { useCallback, useEffect, useMemo, useState } from "react";
import { BellRing, Mail, Plus, Save, Shield, Trash2 } from "lucide-react";
import { api } from "../lib/api";

function CodeBlock({ value, testId }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch (error) {
      console.error("Could not copy monitoring setup command", error);
    }
  }
  return <div className="relative rounded-lg border border-[#232834] bg-[#080a0d] p-4 pr-16">
    <pre className="overflow-x-auto whitespace-pre-wrap break-all font-mono text-xs leading-5 text-amber-200/90" data-testid={testId}>{value}</pre>
    <button type="button" onClick={copy} className="absolute right-3 top-3 rounded-md border border-[#303747] bg-[#11141a] px-2 py-1.5 text-[11px] text-slate-400 hover:text-cyan-300">{copied ? "Copied" : "Copy"}</button>
  </div>;
}

function shellQuote(value) {
  return `'${String(value).replace(/'/g, "'\\''")}'`;
}

function formatCheck(check) {
  if (!check) return "Waiting for first check";
  if (check.up) return `UP · HTTP ${check.status_code} · ${check.latency_ms} ms`;
  return `DOWN${check.status_code ? ` · HTTP ${check.status_code}` : ""}${check.error ? ` · ${check.error}` : ""}`;
}

export function RemoteMonitoringSetup() {
  const [agents, setAgents] = useState([]);
  const [sites, setSites] = useState([]);
  const [domains, setDomains] = useState([]);
  const [settings, setSettings] = useState({});
  const [agentName, setAgentName] = useState("");
  const [siteName, setSiteName] = useState("");
  const [siteUrl, setSiteUrl] = useState("");
  const [domainName, setDomainName] = useState("");
  const [registrarName, setRegistrarName] = useState("");
  const [domainRecipient, setDomainRecipient] = useState("");
  const [remindDaysBefore, setRemindDaysBefore] = useState(15);
  const [reminderTime, setReminderTime] = useState("");
  const [domainEdits, setDomainEdits] = useState({});
  const [dashboardUrl, setDashboardUrl] = useState(window.location.origin);
  const [caPath, setCaPath] = useState("");
  const [newAgent, setNewAgent] = useState(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [agentResult, siteResult, domainResult, settingsResult] = await Promise.all([
        api.get("/agents"),
        api.get("/sites"),
        api.get("/domains"),
        api.get("/settings"),
      ]);
      setAgents(Array.isArray(agentResult.data) ? agentResult.data : []);
      setSites(Array.isArray(siteResult.data) ? siteResult.data : []);
      setDomains(Array.isArray(domainResult.data) ? domainResult.data : []);
      setSettings(settingsResult.data || {});
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to load remote monitoring configuration.");
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = window.setInterval(refresh, 15_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const installCommand = useMemo(() => {
    if (!newAgent) return "";
    let apiOrigin;
    try {
      const parsed = new URL(dashboardUrl.trim());
      if (parsed.protocol !== "https:" || parsed.username || parsed.password || parsed.search || parsed.hash || parsed.pathname !== "/") return "Use a trusted HTTPS dashboard origin without a path.";
      apiOrigin = parsed.origin;
    } catch {
      return "Enter a valid dashboard URL above.";
    }
    const caOption = caPath.trim() ? `--cacert ${shellQuote(caPath.trim())}` : "";
    const caEnvironment = caPath.trim() ? `DM_CA_CERT=${shellQuote(caPath.trim())} ` : "";
    const name = shellQuote(newAgent.name);
    return [
      "set -eu",
      "read -rsp 'Paste the agent token shown above: ' TOKEN; echo",
      `curl -fsS ${caOption} -H "X-Agent-Token: $TOKEN" ${shellQuote(`${apiOrigin}/api/agent/script.py`)} -o expedite-agent.py`,
      "unset TOKEN",
      "chmod 600 expedite-agent.py",
      `${caEnvironment}DM_NAME=${name} python3 expedite-agent.py`,
    ].filter(Boolean).join("\n");
  }, [newAgent, dashboardUrl, caPath]);

  async function createAgent(event) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage(""); setNewAgent(null);
    try {
      const parsed = new URL(dashboardUrl.trim());
      if (parsed.protocol !== "https:" || parsed.username || parsed.password || parsed.search || parsed.hash || parsed.pathname !== "/") {
        throw new Error("Set a trusted HTTPS dashboard origin before creating an agent token.");
      }
      const { data } = await api.post("/agents", { name: agentName.trim() });
      setNewAgent(data);
      setAgentName("");
      setMessage(`Agent created for ${data.name}. Save its token now; it cannot be displayed again.`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || requestError.message || "Unable to register agent.");
    } finally {
      setBusy(false);
    }
  }

  async function revokeAgent(agent) {
    if (!window.confirm(`Revoke ${agent.name}'s agent token and remove its telemetry?`)) return;
    setBusy(true); setError("");
    try {
      await api.delete(`/agents/${encodeURIComponent(agent.id)}`);
      if (newAgent?.id === agent.id) setNewAgent(null);
      setMessage(`${agent.name} agent revoked.`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to revoke agent.");
    } finally {
      setBusy(false);
    }
  }

  async function addSite(event) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      await api.post("/sites", { name: siteName.trim(), url: siteUrl.trim() });
      setSiteName(""); setSiteUrl("");
      setMessage("Website check added. First result will appear shortly.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to add website check.");
    } finally {
      setBusy(false);
    }
  }

  async function removeSite(site) {
    if (!window.confirm(`Stop monitoring ${site.name}?`)) return;
    setBusy(true); setError("");
    try {
      await api.delete(`/sites/${encodeURIComponent(site.id)}`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to remove website check.");
    } finally {
      setBusy(false);
    }
  }

  async function addDomain(event) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      await api.post("/domains", {
        domain: domainName.trim(),
        registrar: registrarName.trim(),
        recipient_email: domainRecipient.trim(),
        remind_days_before: Number(remindDaysBefore),
        reminder_time: reminderTime || settings.subscription_reminder_time || "11:00",
      });
      setDomainName(""); setRegistrarName(""); setDomainRecipient(""); setRemindDaysBefore(15);
      setReminderTime(settings.subscription_reminder_time || "11:00");
      setMessage("Domain saved. Expiry lookup runs daily.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to add domain.");
    } finally {
      setBusy(false);
    }
  }

  async function saveDomain(domain) {
    const edits = domainEdits[domain.id] || {};
    setBusy(true); setError(""); setMessage("");
    try {
      await api.put(`/domains/${encodeURIComponent(domain.id)}`, {
        recipient_email: edits.recipient_email ?? domain.recipient_email,
        remind_days_before: Number(edits.remind_days_before ?? domain.remind_days_before),
        reminder_time: edits.reminder_time ?? domain.reminder_time ?? settings.subscription_reminder_time ?? "11:00",
      });
      setDomainEdits((current) => {
        const next = { ...current };
        delete next[domain.id];
        return next;
      });
      setMessage(`Renewal reminder settings updated for ${domain.domain}.`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to update domain reminder.");
    } finally {
      setBusy(false);
    }
  }

  async function removeDomain(domain) {
    if (!window.confirm(`Stop renewal monitoring for ${domain.domain}?`)) return;
    setBusy(true); setError("");
    try {
      await api.delete(`/domains/${encodeURIComponent(domain.id)}`);
      setMessage(`Stopped monitoring ${domain.domain}.`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to remove domain.");
    } finally {
      setBusy(false);
    }
  }

  function updateDomainEdit(domain, key, value) {
    setDomainEdits((current) => ({
      ...current,
      [domain.id]: {
        recipient_email: current[domain.id]?.recipient_email ?? domain.recipient_email,
        remind_days_before: current[domain.id]?.remind_days_before ?? domain.remind_days_before,
        reminder_time: current[domain.id]?.reminder_time ?? domain.reminder_time ?? settings.subscription_reminder_time ?? "11:00",
        [key]: value,
      },
    }));
  }

  return <section className="panel space-y-5 p-5">
    <div>
      <h2 className="font-display text-xl font-semibold text-slate-100">Production monitoring and control</h2>
      <p className="mt-1 text-sm leading-6 text-slate-500">Register one agent per Docker VM. Agents report host/container CPU and memory every 15 seconds and can receive only start, stop, restart, or log requests. New VMs appear in GCP inventory automatically, but need their own agent token to report metrics or accept controls.</p>
    </div>
    <div className="rounded-lg border border-amber-500/25 bg-amber-500/5 p-3 text-xs leading-5 text-amber-900">
      The agent needs access to the Docker socket, which is highly privileged. Keep the token private, use trusted HTTPS, and restrict dashboard ingress to trusted IPs. Stop and restart actions require confirmation.
    </div>
    <div className="grid gap-3 md:grid-cols-2">
      <label className="block text-xs text-slate-400">Dashboard URL reachable from production VMs
        <input value={dashboardUrl} onChange={(event) => setDashboardUrl(event.target.value)} placeholder="https://monitor.example.com" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 font-mono text-xs text-slate-200 outline-none focus:border-cyan-500/50" />
      </label>
      <label className="block text-xs text-slate-400">Dashboard CA certificate path on production VM (needed for self-signed TLS)
        <input value={caPath} onChange={(event) => setCaPath(event.target.value)} placeholder="/etc/ssl/certs/monitor-dashboard.crt" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 font-mono text-xs text-slate-200 outline-none focus:border-cyan-500/50" />
      </label>
    </div>
    <form onSubmit={createAgent} className="flex flex-col gap-2 sm:flex-row">
      <input value={agentName} onChange={(event) => setAgentName(event.target.value)} required maxLength={100} placeholder="VM name, e.g. expint-prod" className="min-w-0 flex-1 rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200 outline-none focus:border-cyan-500/50" />
      <button type="submit" disabled={busy} className="flex items-center justify-center gap-2 rounded-lg bg-cyan-400 px-3 py-2.5 text-xs font-semibold text-slate-950 disabled:opacity-50"><Plus size={14} />Create agent token</button>
    </form>
    {newAgent && <div className="space-y-2 rounded-lg border border-rose-500/30 bg-rose-500/5 p-4">
      <p className="flex items-center gap-2 text-sm font-medium text-rose-900"><Shield size={15} />One-time agent token for {newAgent.name}</p>
      <p className="text-xs leading-5 text-rose-800">Copy this token now. It is not stored in readable form and cannot be recovered; revoke this agent and create another token if lost.</p>
      <CodeBlock value={newAgent.token} testId="agent-enrollment-token" />
      <p className="pt-2 text-xs text-slate-400">On the VM, copy the dashboard CA certificate first if using the self-signed dashboard certificate. Then run:</p>
      <CodeBlock value={installCommand} testId="agent-install-command" />
    </div>}
    {agents.length > 0 && <div className="space-y-2">
      <h3 className="text-sm font-medium text-slate-200">Registered VMs</h3>
      {agents.map((agent) => <div key={agent.id} className="flex items-center justify-between gap-3 rounded-lg border border-[#232834] bg-[#0d1015] px-3 py-3">
        <div className="min-w-0"><p className="truncate text-sm text-slate-200">{agent.name}</p><p className="mt-1 text-[10px] text-slate-500">{agent.online ? "Online" : agent.last_seen ? `Offline · last seen ${new Date(agent.last_seen).toLocaleString()}` : "Waiting for first report"}</p></div>
        <button type="button" onClick={() => revokeAgent(agent)} disabled={busy} aria-label={`Revoke ${agent.name} agent`} className="rounded-md p-2 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300 disabled:opacity-40"><Trash2 size={14} /></button>
      </div>)}
    </div>}
    <div className="border-t border-[#232834] pt-5">
      <h3 className="font-display text-lg font-semibold text-slate-100">Website availability checks</h3>
      <p className="mt-1 text-xs leading-5 text-slate-500">Checks public HTTP(S) pages from this dashboard once per minute. Private IPs and nonstandard ports are rejected. Visitor/page analytics still need the tracking snippet on each website; it records paths, not query strings.</p>
      <form onSubmit={addSite} className="mt-3 grid gap-2 sm:grid-cols-[1fr_2fr_auto]">
        <input value={siteName} onChange={(event) => setSiteName(event.target.value)} required maxLength={100} placeholder="Website name" className="rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200 outline-none focus:border-cyan-500/50" />
        <input value={siteUrl} onChange={(event) => setSiteUrl(event.target.value)} required type="url" placeholder="https://www.example.com/" className="rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 font-mono text-xs text-slate-200 outline-none focus:border-cyan-500/50" />
        <button type="submit" disabled={busy} className="flex items-center justify-center gap-2 rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-3 py-2.5 text-xs font-medium text-cyan-300 disabled:opacity-50"><Plus size={14} />Add check</button>
      </form>
      {sites.length > 0 && <div className="mt-3 space-y-2">{sites.map((site) => <div key={site.id} className="flex items-center justify-between gap-3 rounded-lg border border-[#232834] bg-[#0d1015] px-3 py-3">
        <div className="min-w-0"><p className="truncate text-sm text-slate-200">{site.name}</p><p className="truncate font-mono text-[10px] text-slate-500">{site.url}</p><p className={`mt-1 text-[10px] ${site.check?.up ? "text-emerald-300" : site.check ? "text-rose-300" : "text-amber-300"}`}>{formatCheck(site.check)}</p></div>
        <button type="button" onClick={() => removeSite(site)} disabled={busy} aria-label={`Remove ${site.name} website check`} className="rounded-md p-2 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300 disabled:opacity-40"><Trash2 size={14} /></button>
      </div>)}</div>}
    </div>
    <div className="border-t border-[#232834] pt-5">
      <div className="flex items-center gap-2"><BellRing size={16} className="text-cyan-300" /><h3 className="font-display text-lg font-semibold text-slate-100">Domain renewal reminders</h3></div>
      <p className="mt-1 text-xs leading-5 text-slate-500">Monitor domain expiry, DNS records, nameservers, and linked subscription renewals using each registrar’s configured HTTPS JSON APIs. Domain and linked subscription reminders go to the saved client email. Linked subscription reminders are sent daily at each domain’s configured time while inside its alert-days window, independently of the Alerts master switch. New domains default to {settings.subscription_reminder_time || "11:00"} Asia/Kolkata.</p>
      {!settings.domain_expiry_api_configured && <p role="status" className="mt-3 rounded-md border border-amber-500/25 bg-amber-500/5 p-3 text-xs leading-5 text-amber-900">
        Registrar API is not configured. Set <code>DOMAIN_EXPIRY_PROVIDERS_JSON</code> in the server <code>.env</code>, then restart the app. {settings.domain_expiry_api_error || "Each provider needs an HTTPS expiry API URL and JSON field mapping; DNS, nameserver, and subscription APIs are optional."}
      </p>}
      {!settings.smtp_configured && <p role="status" className="mt-2 flex items-center gap-2 rounded-md border border-amber-500/25 bg-amber-500/5 p-3 text-xs leading-5 text-amber-900"><Mail size={14} />SMTP is not configured. Expiry dates can be checked, but reminder emails will not send until SMTP is configured in the server environment.</p>}
      {settings.domain_expiry_api_registrars && settings.domain_expiry_api_registrars.length > 0 && <p className="mt-2 text-[10px] leading-5 text-slate-500">Configured registrar APIs: {settings.domain_expiry_api_registrars.join(", ")}.</p>}
      <p className="mt-2 text-[10px] leading-5 text-slate-500">Configure one profile per registrar in <code>DOMAIN_EXPIRY_PROVIDERS_JSON</code>; the registrar entered for each domain must match a profile name. Profiles map HTTPS GET endpoints and JSON field paths, so providers with different API formats can be configured independently. Keep credentials only in the server <code>.env</code>; they are not stored with domains or shown here.</p>
      {settings.registrar_api_capabilities && Object.keys(settings.registrar_api_capabilities).length > 0 && <p className="mt-2 text-[10px] leading-5 text-slate-500">Configured API capabilities: {Object.entries(settings.registrar_api_capabilities).map(([name, capabilities]) => `${name} (${capabilities.join(", ")})`).join("; ")}.</p>}
      <form onSubmit={addDomain} className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-6">
        <input value={domainName} onChange={(event) => setDomainName(event.target.value)} required maxLength={253} placeholder="Registered domain, e.g. example.com" className="rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 font-mono text-xs text-slate-200 outline-none focus:border-cyan-500/50" />
        <input value={registrarName} onChange={(event) => setRegistrarName(event.target.value)} required maxLength={100} placeholder="Registrar, e.g. GoDaddy or Cloudflare" className="rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200 outline-none focus:border-cyan-500/50" />
        <input value={domainRecipient} onChange={(event) => setDomainRecipient(event.target.value)} required type="email" maxLength={254} placeholder="Client email" className="rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200 outline-none focus:border-cyan-500/50" />
        <label className="flex items-center gap-2 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-400">Alert days before
          <input value={remindDaysBefore} onChange={(event) => setRemindDaysBefore(event.target.value)} required type="number" min="0" max="365" className="w-16 rounded border border-[#303747] bg-[#0d1015] px-2 py-1 text-sm text-slate-200" />
        </label>
        <label className="flex items-center gap-2 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-400">Mail time (IST)
          <input value={reminderTime || settings.subscription_reminder_time || "11:00"} onChange={(event) => setReminderTime(event.target.value)} required type="time" className="min-w-0 flex-1 rounded border border-[#303747] bg-[#0d1015] px-2 py-1 text-sm text-slate-200" />
        </label>
        <button type="submit" disabled={busy} className="flex items-center justify-center gap-2 rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-3 py-2.5 text-xs font-medium text-cyan-300 disabled:opacity-50"><Plus size={14} />Add domain</button>
      </form>
      {domains.length > 0 && <div className="mt-3 space-y-2">{domains.map((domain) => {
        const edits = domainEdits[domain.id] || {};
        const days = domain.days_remaining;
        const expiryStatus = domain.lookup_error
          ? `Lookup failed: ${domain.lookup_error}`
          : domain.expiry_date
            ? days < 0 ? `Expired ${Math.abs(days)} days ago` : days === 0 ? "Expires today" : `${days} days remaining`
            : "Waiting for first lookup";
        return <article key={domain.id} className="rounded-lg border border-[#232834] bg-[#0d1015] p-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-slate-200">{domain.domain}</p>
              <p className="mt-1 text-[10px] text-slate-500">Registrar: {domain.registrar} · Expiry: {domain.expiry_date || "Not available"} · {expiryStatus}</p>
              {domain.last_checked_at && <p className="mt-1 text-[10px] text-slate-600">Last checked {new Date(domain.last_checked_at).toLocaleString()}</p>}
              {domain.notification_error && <p role="alert" className="mt-1 text-[10px] text-amber-300">Reminder email not sent: {domain.notification_error}</p>}
              {domain.last_notified_expiry === domain.expiry_date && <p className="mt-1 text-[10px] text-emerald-300">Reminder sent for this expiry date</p>}
              {domain.resource_errors && Object.entries(domain.resource_errors).map(([resource, errorText]) => <p key={resource} role="alert" className="mt-1 text-[10px] text-amber-300">{resource} lookup failed: {errorText}</p>)}
            </div>
            <button type="button" onClick={() => removeDomain(domain)} disabled={busy} aria-label={`Stop monitoring ${domain.domain}`} className="rounded-md p-2 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300 disabled:opacity-40"><Trash2 size={14} /></button>
          </div>
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <label className="min-w-[220px] flex-1 text-[10px] text-slate-500">Client email
              <input value={edits.recipient_email ?? domain.recipient_email} onChange={(event) => updateDomainEdit(domain, "recipient_email", event.target.value)} required type="email" maxLength={254} className="mt-1 w-full rounded border border-[#303747] bg-[#080a0d] px-2 py-1.5 text-xs text-slate-200" />
            </label>
            <label className="text-[10px] text-slate-500">Alert days before
              <input value={edits.remind_days_before ?? domain.remind_days_before} onChange={(event) => updateDomainEdit(domain, "remind_days_before", event.target.value)} required type="number" min="0" max="365" className="mt-1 block w-24 rounded border border-[#303747] bg-[#080a0d] px-2 py-1.5 text-xs text-slate-200" />
            </label>
            <label className="text-[10px] text-slate-500">Mail time (IST)
              <input value={edits.reminder_time ?? domain.reminder_time ?? settings.subscription_reminder_time ?? "11:00"} onChange={(event) => updateDomainEdit(domain, "reminder_time", event.target.value)} required type="time" className="mt-1 block w-28 rounded border border-[#303747] bg-[#080a0d] px-2 py-1.5 text-xs text-slate-200" />
            </label>
            <button type="button" onClick={() => saveDomain(domain)} disabled={busy} className="flex items-center gap-1.5 rounded-md border border-[#303747] px-2.5 py-1.5 text-xs text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300 disabled:opacity-50"><Save size={13} />Save</button>
          </div>
          {!!domain.nameservers?.length && <div className="mt-3 border-t border-[#232834] pt-3">
            <p className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Nameservers</p>
            <p className="mt-1 break-all font-mono text-[10px] text-slate-300">{domain.nameservers.join(", ")}</p>
          </div>}
          {!!domain.dns_records?.length && <div className="mt-3 border-t border-[#232834] pt-3">
            <p className="text-[10px] font-medium uppercase tracking-wide text-slate-500">DNS records</p>
            <div className="mt-1 space-y-1">{domain.dns_records.map((record, index) => <p key={`${record.type || "record"}-${record.name || index}-${index}`} className="break-all font-mono text-[10px] text-slate-400">
              {record.type || "Record"} · {record.name || "@"} → {record.value || "—"}{record.ttl != null ? ` · TTL ${record.ttl}` : ""}
            </p>)}</div>
          </div>}
          {!!domain.subscriptions?.length && <div className="mt-3 border-t border-[#232834] pt-3">
            <p className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Linked subscriptions</p>
            <div className="mt-1 space-y-2">{domain.subscriptions.map((subscription) => <div key={subscription.id}>
              <p className="text-[10px] text-slate-300">{subscription.name} · expires {subscription.expiry_date} · {subscription.days_remaining == null ? "date unavailable" : subscription.days_remaining < 0 ? `expired ${Math.abs(subscription.days_remaining)} days ago` : `${subscription.days_remaining} days remaining`}</p>
              {subscription.notification_error && <p role="alert" className="mt-0.5 text-[10px] text-amber-300">Subscription alert not sent: {subscription.notification_error}</p>}
              {subscription.last_notified_date && <p className="mt-0.5 text-[10px] text-emerald-300">Last renewal alert sent {subscription.last_notified_date}</p>}
            </div>)}</div>
          </div>}
        </article>;
      })}</div>}
    </div>
    {message && <p role="status" className="text-xs text-emerald-300">{message}</p>}
    {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
  </section>;
}
