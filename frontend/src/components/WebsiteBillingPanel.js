import { useCallback, useEffect, useState } from "react";
import { Clock3, Mail, Plus, RotateCcw, Send, Square, Trash2 } from "lucide-react";
import { api } from "../lib/api";

const currencies = ["INR", "USD", "EUR", "GBP", "AUD", "CAD", "SGD"];
const reminderFrequencies = [
  ["daily", "Every day"],
  ["weekly", "Every week"],
  ["every_15_days", "Every 15 days"],
  ["monthly", "Every month"],
];

function localDateTimeValue(date = new Date()) {
  const adjusted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return adjusted.toISOString().slice(0, 16);
}

function displayDate(value) {
  return value ? new Date(value).toLocaleString() : "Ongoing";
}

function displayCurrency(amount, currency) {
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency,
    maximumFractionDigits: 2,
  }).format(amount);
}

export function WebsiteBillingPanel() {
  const [sites, setSites] = useState([]);
  const [entries, setEntries] = useState([]);
  const [siteId, setSiteId] = useState("");
  const [startsAt, setStartsAt] = useState(localDateTimeValue);
  const [endsAt, setEndsAt] = useState("");
  const [hourlyRate, setHourlyRate] = useState("");
  const [currency, setCurrency] = useState("INR");
  const [reminderFrequency, setReminderFrequency] = useState("");
  const [reminderTime, setReminderTime] = useState("11:00");
  const [reminderRecipients, setReminderRecipients] = useState("");
  const [smtpConfigured, setSmtpConfigured] = useState(false);
  const [previousAmount, setPreviousAmount] = useState("");
  const [openEntryForm, setOpenEntryForm] = useState("");
  const [scheduleDraft, setScheduleDraft] = useState(null);
  const [emailRecipients, setEmailRecipients] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [entryNotice, setEntryNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [billingResult, siteResult, settingsResult] = await Promise.all([
      api.get("/billing"),
      api.get("/sites"),
      api.get("/settings"),
    ]);
    const nextSites = Array.isArray(siteResult.data) ? siteResult.data : [];
    setEntries(Array.isArray(billingResult.data) ? billingResult.data : []);
    setSites(nextSites);
    setSmtpConfigured(Boolean(settingsResult.data?.smtp_configured));
    setSiteId((current) => current || nextSites[0]?.id || "");
  }, []);

  useEffect(() => {
    refresh().catch((requestError) => setError(requestError.response?.data?.detail || "Unable to load website billing."));
    const timer = window.setInterval(() => {
      refresh().catch((requestError) => setError(requestError.response?.data?.detail || "Unable to refresh billing totals."));
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  async function createEntry(event) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      await api.post("/billing", {
        site_id: siteId,
        starts_at: new Date(startsAt).toISOString(),
        ends_at: endsAt ? new Date(endsAt).toISOString() : null,
        hourly_rate: Number(hourlyRate),
        currency,
        reminder_frequency: reminderFrequency || null,
        reminder_time: reminderTime,
        reminder_recipients: reminderRecipients,
      });
      setHourlyRate("");
      setEndsAt("");
      setStartsAt(localDateTimeValue());
      setReminderFrequency("");
      setReminderRecipients("");
      setMessage("Website billing started. Live and downtime totals update from monitoring checks.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to create the billing entry.");
    } finally {
      setBusy(false);
    }
  }

  async function addPreviousAmount(event, entryId) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      await api.post(`/billing/${encodeURIComponent(entryId)}/previous-amount`, {
        amount: Number(previousAmount),
      });
      setOpenEntryForm("");
      setPreviousAmount("");
      setMessage("Previous amount was added to the estimated payable.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to add the previous amount.");
    } finally {
      setBusy(false);
    }
  }

  async function stopEntry(entry, recipients) {
    setBusy(true); setError(""); setMessage("");
    setEntryNotice(null);
    try {
      await api.post(`/billing/${encodeURIComponent(entry.id)}/stop`, { recipients });
      setOpenEntryForm("");
      setEmailRecipients("");
      setEntryNotice({ entryId: entry.id, text: `Billing stopped and statement emailed for ${entry.website_name}.` });
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to stop website billing.");
      refresh().catch((refreshError) => setError(
        `${requestError.response?.data?.detail || "Unable to stop website billing."} Billing status could not be refreshed: ${refreshError.response?.data?.detail || refreshError.message}`,
      ));
    } finally {
      setBusy(false);
    }
  }

  async function sendEntryEmail(entry, recipients) {
    setBusy(true); setError(""); setMessage("");
    setEntryNotice(null);
    try {
      await api.post(`/billing/${encodeURIComponent(entry.id)}/email`, { recipients });
      setOpenEntryForm("");
      setEmailRecipients("");
      setEntryNotice({ entryId: entry.id, text: `Billing statement sent for ${entry.website_name}.` });
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to send the billing email.");
    } finally {
      setBusy(false);
    }
  }

  async function saveSchedule(event, entryId) {
    event.preventDefault();
    if (!scheduleDraft) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await api.put(`/billing/${encodeURIComponent(entryId)}/schedule`, scheduleDraft);
      setOpenEntryForm("");
      setScheduleDraft(null);
      setMessage("Billing email schedule updated.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to update the billing email schedule.");
    } finally {
      setBusy(false);
    }
  }

  async function deleteEntry(entry) {
    if (!window.confirm(`Delete the billing record for ${entry.website_name}?`)) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await api.delete(`/billing/${encodeURIComponent(entry.id)}`);
      setMessage("Billing record deleted.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to delete the billing record.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="space-y-5">
    <section className="panel p-5">
      <div className="mb-5 flex items-center gap-3">
        <div className="rounded-lg bg-cyan-400/10 p-2 text-cyan-300"><Clock3 size={18} /></div>
        <div>
          <h2 className="font-display text-2xl font-semibold text-slate-100">Live website billing</h2>
          <p className="mt-1 text-xs text-slate-500">Charge only for monitored live time; downtime is tracked separately.</p>
        </div>
      </div>
      <form onSubmit={createEntry} className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
        <label className="text-xs text-slate-400">Monitored website
          <select required value={siteId} onChange={(event) => setSiteId(event.target.value)} disabled={!sites.length} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2.5 text-sm text-stone-700">
            {!sites.length && <option value="">Add a website in Setup first</option>}
            {sites.map((site) => <option key={site.id} value={site.id}>{site.name}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-400">Billing starts
          <input required type="datetime-local" value={startsAt} onChange={(event) => setStartsAt(event.target.value)} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2.5 text-sm text-stone-700" />
        </label>
        <label className="text-xs text-slate-400">Billing ends (optional)
          <input type="datetime-local" value={endsAt} onChange={(event) => setEndsAt(event.target.value)} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2.5 text-sm text-stone-700" />
        </label>
        <label className="text-xs text-slate-400">Hourly rate
          <input required type="number" min="0.01" step="0.01" value={hourlyRate} onChange={(event) => setHourlyRate(event.target.value)} placeholder="e.g. 500" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2.5 text-sm text-stone-700" />
        </label>
        <div className="flex items-end gap-2">
          <label className="min-w-0 flex-1 text-xs text-slate-400">Currency
            <select value={currency} onChange={(event) => setCurrency(event.target.value)} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2.5 text-sm text-stone-700">
              {currencies.map((code) => <option key={code} value={code}>{code}</option>)}
            </select>
          </label>
          <button type="submit" disabled={busy || !sites.length} className="flex shrink-0 items-center gap-2 rounded-lg bg-cyan-400 px-3 py-2.5 text-xs font-semibold text-slate-950 hover:bg-cyan-300 disabled:opacity-50"><Plus size={14} />Add</button>
        </div>
        <label className="text-xs text-slate-400">Scheduled email
          <select value={reminderFrequency} onChange={(event) => setReminderFrequency(event.target.value)} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2.5 text-sm text-stone-700">
            <option value="">Not set</option>
            {reminderFrequencies.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-400">Email time (IST)
          <input type="time" value={reminderTime} onChange={(event) => setReminderTime(event.target.value)} disabled={!reminderFrequency} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2.5 text-sm text-stone-700 disabled:bg-stone-100 disabled:text-stone-400" />
        </label>
        <label className="text-xs text-slate-400 sm:col-span-2">Recipient email addresses
          <input value={reminderRecipients} onChange={(event) => setReminderRecipients(event.target.value)} disabled={!reminderFrequency} required={Boolean(reminderFrequency)} maxLength={2000} placeholder="client@example.com; finance@example.com" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2.5 text-sm text-stone-700 disabled:bg-stone-100 disabled:text-stone-400" />
        </label>
      </form>
      <p className="mt-3 text-xs leading-5 text-slate-500">Monitoring checks run about once per minute. Scheduled emails repeat from the billing start date at the selected IST time. Time before the first check or while the monitoring host was unavailable is not inferred. Previous amounts are added directly to the estimated payable.</p>
      {!smtpConfigured && <p className="mt-2 text-xs text-amber-300">SMTP is not configured on the server; email sending will fail until it is configured.</p>}
      {message && <p role="status" className="mt-3 text-xs text-emerald-300">{message}</p>}
      {error && <p role="alert" className="mt-3 text-xs text-rose-300">{error}</p>}
    </section>

    <section className="space-y-3">
      {!entries.length && <div className="panel px-5 py-12 text-center text-sm text-slate-500">No website billing records yet.</div>}
      {entries.map((entry) => <article key={entry.id} className="panel p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="font-display text-lg font-semibold text-slate-100">{entry.website_name}</h3>
              <span className={`rounded-full border px-2 py-0.5 text-[10px] ${entry.active ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-300" : "border-slate-500/25 bg-slate-500/10 text-slate-400"}`}>{entry.active ? "Billing active" : "Billing ended"}</span>
            </div>
            {entryNotice?.entryId === entry.id && <p role="status" className="mt-1 text-xs text-emerald-300">{entryNotice.text}</p>}
            <a href={entry.website_url} target="_blank" rel="noreferrer" className="mt-1 block truncate text-xs text-cyan-300 hover:underline">{entry.website_url}</a>
            <p className="mt-2 text-xs text-slate-500">{displayDate(entry.starts_at)} — {displayDate(entry.ends_at)}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => setOpenEntryForm(openEntryForm === `backfill:${entry.id}` ? "" : `backfill:${entry.id}`)} disabled={busy} className="flex items-center gap-1.5 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300 disabled:opacity-50"><RotateCcw size={13} />Add previous amount</button>
            {entry.active && <button type="button" onClick={() => { const key = `stop:${entry.id}`; setOpenEntryForm(openEntryForm === key ? "" : key); setEmailRecipients(""); }} disabled={busy} className="flex items-center gap-1.5 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 hover:border-amber-500/40 hover:text-amber-300 disabled:opacity-50"><Square size={12} />Stop</button>}
            <button type="button" onClick={() => deleteEntry(entry)} disabled={busy} aria-label={`Delete ${entry.website_name} billing`} className="rounded-lg border border-[#303747] p-2 text-slate-500 hover:border-rose-500/40 hover:text-rose-300 disabled:opacity-50"><Trash2 size={14} /></button>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#232834] bg-[#0d1015] p-3">
          <div className="flex items-center gap-2 text-xs">
            <Mail size={14} className="text-cyan-300" />
            {entry.email_schedule?.frequency
              ? <span className="text-slate-300">Scheduled email: {reminderFrequencies.find(([value]) => value === entry.email_schedule.frequency)?.[1] || entry.email_schedule.frequency} at {entry.email_schedule.time} IST · {entry.email_schedule.recipients}</span>
              : <span className="text-amber-300">Scheduler mail is not set.</span>}
            {entry.email_schedule?.notification_error && <span role="alert" className="text-rose-300">{entry.email_schedule.notification_error}</span>}
          </div>
          <div className="flex gap-2">
            {entry.active && <button type="button" onClick={() => {
              const key = `schedule:${entry.id}`;
              const nextDraft = entry.email_schedule
                ? { frequency: entry.email_schedule.frequency, reminder_time: entry.email_schedule.time, recipients: entry.email_schedule.recipients }
                : { frequency: null, reminder_time: "11:00", recipients: "" };
              setScheduleDraft(nextDraft);
              setOpenEntryForm(openEntryForm === key ? "" : key);
            }} disabled={busy} className="rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300 disabled:opacity-50">{entry.email_schedule?.frequency ? "Edit schedule" : "Set schedule"}</button>}
            <button type="button" onClick={() => { const key = `send:${entry.id}`; setOpenEntryForm(openEntryForm === key ? "" : key); setEmailRecipients(""); }} disabled={busy} className="flex items-center gap-1.5 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300 disabled:opacity-50"><Send size={13} />Send email now</button>
          </div>
        </div>
        <div className="mt-4 grid gap-3 sm:grid-cols-5">
          <div className="rounded-lg border border-[#232834] bg-[#0d1015] p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Live time</p><p className="mt-1 font-mono text-lg text-emerald-300">{entry.live_hours.toFixed(2)} h</p></div>
          <div className="rounded-lg border border-[#232834] bg-[#0d1015] p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Downtime</p><p className="mt-1 font-mono text-lg text-rose-300">{entry.downtime_hours.toFixed(2)} h</p></div>
          <div className="rounded-lg border border-[#232834] bg-[#0d1015] p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Hourly rate</p><p className="mt-1 font-mono text-lg text-slate-200">{displayCurrency(entry.hourly_rate, entry.currency)} / h</p></div>
          <div className="rounded-lg border border-[#232834] bg-[#0d1015] p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Previous amount</p><p className="mt-1 font-mono text-lg text-slate-200">{displayCurrency(entry.previous_amount || 0, entry.currency)}</p></div>
          <div className="rounded-lg border border-cyan-500/20 bg-cyan-500/5 p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Estimated payable</p><p className="mt-1 font-mono text-lg text-cyan-200">{displayCurrency(entry.amount, entry.currency)}</p></div>
        </div>
        {openEntryForm === `backfill:${entry.id}` && <form onSubmit={(event) => addPreviousAmount(event, entry.id)} className="mt-4 flex flex-wrap items-end gap-3 rounded-lg border border-[#232834] bg-[#0d1015] p-3">
          <label className="text-xs text-slate-400">Previous amount ({entry.currency})
            <input required type="number" min="0.01" step="0.01" value={previousAmount} onChange={(event) => setPreviousAmount(event.target.value)} className="mt-1 block w-40 rounded-lg border border-[#303747] bg-white px-3 py-2 text-sm text-stone-700" />
          </label>
          <button type="submit" disabled={busy} className="rounded-lg bg-cyan-400 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-300 disabled:opacity-50">Add amount</button>
        </form>}
        {openEntryForm === `schedule:${entry.id}` && scheduleDraft && <form onSubmit={(event) => saveSchedule(event, entry.id)} className="mt-4 grid gap-3 rounded-lg border border-[#232834] bg-[#0d1015] p-3 sm:grid-cols-3">
          <label className="text-xs text-slate-400">Scheduled email
            <select value={scheduleDraft.frequency || ""} onChange={(event) => setScheduleDraft({ ...scheduleDraft, frequency: event.target.value || null })} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2 text-sm text-stone-700">
              <option value="">Not set</option>
              {reminderFrequencies.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label className="text-xs text-slate-400">Email time (IST)
            <input type="time" required value={scheduleDraft.reminder_time} onChange={(event) => setScheduleDraft({ ...scheduleDraft, reminder_time: event.target.value })} disabled={!scheduleDraft.frequency} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2 text-sm text-stone-700 disabled:bg-stone-100 disabled:text-stone-400" />
          </label>
          <label className="text-xs text-slate-400">Recipient email addresses
            <input value={scheduleDraft.recipients} onChange={(event) => setScheduleDraft({ ...scheduleDraft, recipients: event.target.value })} disabled={!scheduleDraft.frequency} required={Boolean(scheduleDraft.frequency)} maxLength={2000} placeholder="client@example.com; finance@example.com" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-white px-3 py-2 text-sm text-stone-700 disabled:bg-stone-100 disabled:text-stone-400" />
          </label>
          <div className="flex gap-2 sm:col-span-3"><button type="submit" disabled={busy} className="rounded-lg bg-cyan-400 px-3 py-2 text-xs font-semibold text-slate-950 disabled:opacity-50">Save schedule</button><button type="button" onClick={() => { setOpenEntryForm(""); setScheduleDraft(null); }} className="rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300">Cancel</button></div>
        </form>}
        {openEntryForm === `send:${entry.id}` && <form onSubmit={(event) => { event.preventDefault(); sendEntryEmail(entry, emailRecipients); }} className="mt-4 flex flex-wrap items-end gap-3 rounded-lg border border-[#232834] bg-[#0d1015] p-3">
          <label className="min-w-[220px] flex-1 text-xs text-slate-400">Send statement to
            <input required value={emailRecipients} onChange={(event) => setEmailRecipients(event.target.value)} maxLength={2000} placeholder="client@example.com; finance@example.com" className="mt-1 block w-full rounded-lg border border-[#303747] bg-white px-3 py-2 text-sm text-stone-700" />
          </label>
          <button type="submit" disabled={busy} className="flex items-center gap-1.5 rounded-lg bg-cyan-400 px-3 py-2 text-xs font-semibold text-slate-950 disabled:opacity-50"><Send size={13} />Send statement</button>
        </form>}
        {openEntryForm === `stop:${entry.id}` && <form onSubmit={(event) => { event.preventDefault(); stopEntry(entry, emailRecipients); }} className="mt-4 flex flex-wrap items-end gap-3 rounded-lg border border-amber-500/20 bg-[#0d1015] p-3">
          <label className="min-w-[220px] flex-1 text-xs text-slate-400">Stop billing and email statement to
            <input required value={emailRecipients} onChange={(event) => setEmailRecipients(event.target.value)} maxLength={2000} placeholder="client@example.com; finance@example.com" className="mt-1 block w-full rounded-lg border border-[#303747] bg-white px-3 py-2 text-sm text-stone-700" />
          </label>
          <button type="submit" disabled={busy} className="rounded-lg bg-amber-400 px-3 py-2 text-xs font-semibold text-slate-950 disabled:opacity-50">Stop &amp; email</button>
        </form>}
      </article>)}
    </section>
  </div>;
}
