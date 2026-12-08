import { useCallback, useEffect, useState } from "react";
import { BellRing, KeyRound, Mail, Plus, Save, Trash2 } from "lucide-react";
import { api } from "../lib/api";

const fieldClass = "mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200 outline-none focus:border-cyan-500/50";

function credentialFields(provider, values, setValues) {
  const update = (key) => (event) => setValues({ ...values, [key]: event.target.value });
  if (provider === "godaddy") {
    return <>
      <label className="text-xs text-slate-400">GoDaddy API key<input autoComplete="new-password" type="password" value={values.api_key || ""} onChange={update("api_key")} required className={fieldClass} /></label>
      <label className="text-xs text-slate-400">GoDaddy API secret<input autoComplete="new-password" type="password" value={values.api_secret || ""} onChange={update("api_secret")} required className={fieldClass} /></label>
    </>;
  }
  if (provider === "cloudflare") {
    return <>
      <label className="text-xs text-slate-400">Cloudflare account ID<input autoComplete="off" value={values.account_id || ""} onChange={update("account_id")} required pattern="[A-Fa-f0-9]{32}" title="Enter the 32-character Cloudflare account ID" className={fieldClass} /></label>
      <label className="text-xs text-slate-400">Cloudflare zone ID<input autoComplete="off" value={values.zone_id || ""} onChange={update("zone_id")} required pattern="[A-Fa-f0-9]{32}" title="Enter the 32-character Cloudflare zone ID for this domain" className={fieldClass} /></label>
      <label className="text-xs text-slate-400 md:col-span-2">Cloudflare API token<input autoComplete="new-password" type="password" value={values.api_token || ""} onChange={update("api_token")} required className={fieldClass} /></label>
    </>;
  }
  return null;
}

export function DomainRenewalPanel() {
  const [domains, setDomains] = useState([]);
  const [settings, setSettings] = useState({});
  const [domainName, setDomainName] = useState("");
  const [provider, setProvider] = useState("godaddy");
  const [registrar, setRegistrar] = useState("");
  const [credentials, setCredentials] = useState({});
  const [recipient, setRecipient] = useState("");
  const [remindDaysBefore, setRemindDaysBefore] = useState("15");
  const [reminderTime, setReminderTime] = useState("");
  const [edits, setEdits] = useState({});
  const [credentialEdits, setCredentialEdits] = useState({});
  const [editingCredentials, setEditingCredentials] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [domainResult, settingsResult] = await Promise.all([
      api.get("/domains"),
      api.get("/settings"),
    ]);
    setDomains(Array.isArray(domainResult.data) ? domainResult.data : []);
    setSettings(settingsResult.data || {});
  }, []);

  useEffect(() => {
    refresh().catch((requestError) => setError(
      requestError.response?.data?.detail || "Unable to load domain renewal settings.",
    ));
    const timer = window.setInterval(() => {
      refresh().catch((requestError) => setError(
        requestError.response?.data?.detail || "Unable to refresh domain renewal settings.",
      ));
    }, 15_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  async function addDomain(event) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      await api.post("/domains", {
        domain: domainName.trim(),
        registrar: provider === "configured" ? registrar.trim() : "",
        provider,
        ...credentials,
        recipient_email: recipient.trim(),
        remind_days_before: Number(remindDaysBefore),
        reminder_time: reminderTime || settings.subscription_reminder_time || "11:00",
      });
      setDomainName("");
      setRegistrar("");
      setCredentials({});
      setRecipient("");
      setRemindDaysBefore("15");
      setMessage("Domain saved. Expiry lookup runs daily.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to add domain.");
    } finally {
      setBusy(false);
    }
  }

  async function saveDomain(domain) {
    const changes = edits[domain.id] || {};
    setBusy(true); setError(""); setMessage("");
    try {
      await api.put(`/domains/${encodeURIComponent(domain.id)}`, {
        recipient_email: changes.recipient_email ?? domain.recipient_email,
        remind_days_before: Number(changes.remind_days_before ?? domain.remind_days_before),
        reminder_time: changes.reminder_time ?? domain.reminder_time ?? "11:00",
      });
      setEdits((current) => {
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

  async function saveCredentials(domain) {
    const values = credentialEdits[domain.id] || {};
    setBusy(true); setError(""); setMessage("");
    try {
      await api.put(`/domains/${encodeURIComponent(domain.id)}/credentials`, {
        provider: domain.provider,
        ...values,
      });
      setEditingCredentials("");
      setCredentialEdits((current) => {
        const next = { ...current };
        delete next[domain.id];
        return next;
      });
      setMessage(`Registrar credentials updated for ${domain.domain}.`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to update registrar credentials.");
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
    setEdits((current) => ({
      ...current,
      [domain.id]: {
        recipient_email: current[domain.id]?.recipient_email ?? domain.recipient_email,
        remind_days_before: current[domain.id]?.remind_days_before ?? domain.remind_days_before,
        reminder_time: current[domain.id]?.reminder_time ?? domain.reminder_time ?? "11:00",
        [key]: value,
      },
    }));
  }

  return <section className="panel space-y-5 p-5">
    <div>
      <div className="flex items-center gap-2"><BellRing size={17} className="text-cyan-300" /><h2 className="font-display text-xl font-semibold text-slate-100">Domain renewal reminders</h2></div>
      <p className="mt-1 text-xs leading-5 text-slate-500">Add a registrar connection for each domain. Credentials are encrypted before being saved; each customer can use their own registrar account and Cloudflare zone. Reminders are sent daily at the configured IST time when expiry is inside the alert window. Enter multiple recipient emails separated by commas or semicolons.</p>
    </div>
    {!settings.smtp_configured && <p role="status" className="flex items-center gap-2 rounded-md border border-amber-500/25 bg-amber-500/5 p-3 text-xs leading-5 text-amber-900"><Mail size={14} />SMTP is not configured. Expiry checks still work, but reminder emails need SMTP configured on the server.</p>}
    {!settings.domain_credentials_encryption_configured && <p role="alert" className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3 text-xs leading-5 text-amber-900">Registrar credential encryption is unavailable. Check that the server's persistent data directory is writable and any legacy encryption key matches the saved key.</p>}
    <form onSubmit={addDomain} className="grid gap-3 rounded-lg border border-[#232834] bg-[#0d1015] p-4 md:grid-cols-2">
      <label className="text-xs text-slate-400">Domain name
        <input value={domainName} onChange={(event) => setDomainName(event.target.value)} required maxLength={253} placeholder="example.com" className={fieldClass} />
      </label>
      <label className="text-xs text-slate-400">Registrar provider
        <select value={provider} onChange={(event) => { setProvider(event.target.value); setCredentials({}); }} className={fieldClass}>
          <option value="godaddy">GoDaddy</option>
          <option value="cloudflare">Cloudflare</option>
          {settings.domain_expiry_api_registrars?.length > 0 && <option value="configured">Other (server-configured)</option>}
        </select>
      </label>
      {provider === "configured" ? <label className="text-xs text-slate-400">Configured registrar name
        <input value={registrar} onChange={(event) => setRegistrar(event.target.value)} required maxLength={100} placeholder="Provider name from server configuration" className={fieldClass} />
      </label> : credentialFields(provider, credentials, setCredentials)}
      <label className="text-xs text-slate-400">Client email addresses
        <input value={recipient} onChange={(event) => setRecipient(event.target.value)} required maxLength={2000} placeholder="client@example.com; finance@example.com" className={fieldClass} />
      </label>
      <label className="text-xs text-slate-400">Alert days before expiry
        <input value={remindDaysBefore} onChange={(event) => setRemindDaysBefore(event.target.value)} required type="number" min="0" max="365" className={fieldClass} />
      </label>
      <label className="text-xs text-slate-400">Mail time (IST)
        <input value={reminderTime || settings.subscription_reminder_time || "11:00"} onChange={(event) => setReminderTime(event.target.value)} required type="time" className={fieldClass} />
      </label>
      <button type="submit" disabled={busy || (provider !== "configured" && !settings.domain_credentials_encryption_configured)} className="flex items-center justify-center gap-2 rounded-lg bg-cyan-400 px-3 py-2.5 text-xs font-semibold text-slate-950 disabled:opacity-50"><Plus size={14} />Add domain</button>
    </form>

    <div className="space-y-3">
      {!domains.length && <div className="rounded-lg border border-dashed border-[#303747] px-5 py-10 text-center text-sm text-slate-500">No monitored domains yet.</div>}
      {domains.map((domain) => {
        const changes = edits[domain.id] || {};
        const dayCount = domain.days_remaining;
        const status = domain.lookup_error
          ? `Lookup failed: ${domain.lookup_error}`
          : domain.expiry_date
            ? dayCount < 0 ? `Expired ${Math.abs(dayCount)} days ago` : dayCount === 0 ? "Expires today" : `${dayCount} days remaining`
            : "Waiting for first lookup";
        const savedProvider = domain.provider === "godaddy" ? "GoDaddy" : domain.provider === "cloudflare" ? "Cloudflare" : domain.registrar;
        return <article key={domain.id} className="rounded-lg border border-[#232834] bg-[#0d1015] p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-slate-200">{domain.domain}</p>
              <p className="mt-1 text-[10px] text-slate-500">{savedProvider} · Expiry: {domain.expiry_date || "Not available"} · {status}</p>
              {domain.last_checked_at && <p className="mt-1 text-[10px] text-slate-600">Last checked {new Date(domain.last_checked_at).toLocaleString()}</p>}
              {domain.notification_error && <p role="alert" className="mt-1 text-[10px] text-amber-300">Reminder email not sent: {domain.notification_error}</p>}
              {domain.last_notified_expiry === domain.expiry_date && <p className="mt-1 text-[10px] text-emerald-300">Reminder sent for this expiry date</p>}
              {domain.resource_errors && Object.entries(domain.resource_errors).map(([resource, errorText]) => <p key={resource} role="alert" className="mt-1 text-[10px] text-amber-300">{resource} lookup failed: {errorText}</p>)}
            </div>
            <div className="flex items-center gap-1">
              {domain.provider && domain.provider !== "configured" && <button type="button" onClick={() => {
                setCredentialEdits((current) => ({ ...current, [domain.id]: {} }));
                setEditingCredentials(editingCredentials === domain.id ? "" : domain.id);
              }} disabled={busy} className="flex items-center gap-1 rounded-md border border-[#303747] px-2.5 py-2 text-xs text-slate-300"><KeyRound size={13} />{domain.credentials_configured ? "Replace credentials" : "Set credentials"}</button>}
              <button type="button" onClick={() => removeDomain(domain)} disabled={busy} aria-label={`Stop monitoring ${domain.domain}`} className="rounded-md p-2 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300 disabled:opacity-40"><Trash2 size={14} /></button>
            </div>
          </div>
          <div className="mt-3 grid gap-2 md:grid-cols-[2fr_1fr_1fr_auto]">
            <label className="text-[10px] text-slate-500">Client email addresses
              <input value={changes.recipient_email ?? domain.recipient_email} onChange={(event) => updateDomainEdit(domain, "recipient_email", event.target.value)} required maxLength={2000} className={fieldClass} />
            </label>
            <label className="text-[10px] text-slate-500">Alert days
              <input value={changes.remind_days_before ?? domain.remind_days_before} onChange={(event) => updateDomainEdit(domain, "remind_days_before", event.target.value)} required type="number" min="0" max="365" className={fieldClass} />
            </label>
            <label className="text-[10px] text-slate-500">Mail time (IST)
              <input value={changes.reminder_time ?? domain.reminder_time ?? "11:00"} onChange={(event) => updateDomainEdit(domain, "reminder_time", event.target.value)} required type="time" className={fieldClass} />
            </label>
            <button type="button" onClick={() => saveDomain(domain)} disabled={busy} className="mt-4 flex items-center justify-center gap-1.5 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 disabled:opacity-50"><Save size={13} />Save</button>
          </div>
          {editingCredentials === domain.id && <form onSubmit={(event) => { event.preventDefault(); saveCredentials(domain); }} className="mt-3 grid gap-3 border-t border-[#232834] pt-3 md:grid-cols-2">
            <p className="text-xs text-slate-400 md:col-span-2">Credentials aren’t displayed after saving. Enter new credentials to replace the saved ones.</p>
            {credentialFields(domain.provider, credentialEdits[domain.id] || {}, (values) => setCredentialEdits((current) => ({ ...current, [domain.id]: values })))}
            <div className="flex gap-2 md:col-span-2"><button type="submit" disabled={busy || !settings.domain_credentials_encryption_configured} className="rounded-lg bg-cyan-400 px-3 py-2 text-xs font-semibold text-slate-950 disabled:opacity-50">Save credentials</button><button type="button" onClick={() => setEditingCredentials("")} className="rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300">Cancel</button></div>
          </form>}
          {!!domain.nameservers?.length && <div className="mt-3 border-t border-[#232834] pt-3"><p className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Nameservers</p><p className="mt-1 break-all font-mono text-[10px] text-slate-300">{domain.nameservers.join(", ")}</p></div>}
          {!!domain.dns_records?.length && <div className="mt-3 border-t border-[#232834] pt-3"><p className="text-[10px] font-medium uppercase tracking-wide text-slate-500">DNS records</p><div className="mt-1 space-y-1">{domain.dns_records.map((record, index) => <p key={`${record.type || "record"}-${record.name || index}-${index}`} className="break-all font-mono text-[10px] text-slate-400">{record.type || "Record"} · {record.name || "@"} → {record.value || "—"}{record.ttl != null ? ` · TTL ${record.ttl}` : ""}</p>)}</div></div>}
          {!!domain.subscriptions?.length && <div className="mt-3 border-t border-[#232834] pt-3"><p className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Linked subscriptions</p><div className="mt-1 space-y-2">{domain.subscriptions.map((subscription) => <div key={subscription.id}><p className="text-[10px] text-slate-300">{subscription.name} · expires {subscription.expiry_date} · {subscription.days_remaining == null ? "date unavailable" : subscription.days_remaining < 0 ? `expired ${Math.abs(subscription.days_remaining)} days ago` : `${subscription.days_remaining} days remaining`}</p>{subscription.notification_error && <p role="alert" className="mt-0.5 text-[10px] text-amber-300">Subscription alert not sent: {subscription.notification_error}</p>}{subscription.last_notified_date && <p className="mt-0.5 text-[10px] text-emerald-300">Last renewal alert sent {subscription.last_notified_date}</p>}</div>)}</div></div>}
        </article>;
      })}
    </div>
    {message && <p role="status" className="text-xs text-emerald-300">{message}</p>}
    {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
  </section>;
}
