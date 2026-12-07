import { useCallback, useEffect, useState } from "react";
import { Clock3, Plus, RotateCcw, Square, Trash2 } from "lucide-react";
import { api } from "../lib/api";

const currencies = ["INR", "USD", "EUR", "GBP", "AUD", "CAD", "SGD"];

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
  const [backfillId, setBackfillId] = useState("");
  const [previousLiveHours, setPreviousLiveHours] = useState("");
  const [previousDowntimeHours, setPreviousDowntimeHours] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [billingResult, siteResult] = await Promise.all([api.get("/billing"), api.get("/sites")]);
    const nextSites = Array.isArray(siteResult.data) ? siteResult.data : [];
    setEntries(Array.isArray(billingResult.data) ? billingResult.data : []);
    setSites(nextSites);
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
      });
      setHourlyRate("");
      setEndsAt("");
      setStartsAt(localDateTimeValue());
      setMessage("Website billing started. Live and downtime totals update from monitoring checks.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to create the billing entry.");
    } finally {
      setBusy(false);
    }
  }

  async function addPreviousValues(event, entryId) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      await api.post(`/billing/${encodeURIComponent(entryId)}/backfill`, {
        live_hours: Number(previousLiveHours || 0),
        downtime_hours: Number(previousDowntimeHours || 0),
      });
      setBackfillId("");
      setPreviousLiveHours("");
      setPreviousDowntimeHours("");
      setMessage("Previous live and downtime values were added to the totals.");
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to add previous billing values.");
    } finally {
      setBusy(false);
    }
  }

  async function stopEntry(entry) {
    setBusy(true); setError(""); setMessage("");
    try {
      await api.post(`/billing/${encodeURIComponent(entry.id)}/stop`);
      setMessage(`Billing stopped for ${entry.website_name}.`);
      await refresh();
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to stop website billing.");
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
          <select required value={siteId} onChange={(event) => setSiteId(event.target.value)} disabled={!sites.length} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200">
            {!sites.length && <option value="">Add a website in Setup first</option>}
            {sites.map((site) => <option key={site.id} value={site.id}>{site.name}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-400">Billing starts
          <input required type="datetime-local" value={startsAt} onChange={(event) => setStartsAt(event.target.value)} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200" />
        </label>
        <label className="text-xs text-slate-400">Billing ends (optional)
          <input type="datetime-local" value={endsAt} onChange={(event) => setEndsAt(event.target.value)} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200" />
        </label>
        <label className="text-xs text-slate-400">Hourly rate
          <input required type="number" min="0.01" step="0.01" value={hourlyRate} onChange={(event) => setHourlyRate(event.target.value)} placeholder="e.g. 500" className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200" />
        </label>
        <div className="flex items-end gap-2">
          <label className="min-w-0 flex-1 text-xs text-slate-400">Currency
            <select value={currency} onChange={(event) => setCurrency(event.target.value)} className="mt-1.5 w-full rounded-lg border border-[#303747] bg-[#0d1015] px-3 py-2.5 text-sm text-slate-200">
              {currencies.map((code) => <option key={code} value={code}>{code}</option>)}
            </select>
          </label>
          <button type="submit" disabled={busy || !sites.length} className="flex shrink-0 items-center gap-2 rounded-lg bg-cyan-400 px-3 py-2.5 text-xs font-semibold text-slate-950 hover:bg-cyan-300 disabled:opacity-50"><Plus size={14} />Add</button>
        </div>
      </form>
      <p className="mt-3 text-xs leading-5 text-slate-500">Monitoring checks run about once per minute. Time before the first check or while the monitoring host was unavailable is not inferred; add prior live and downtime hours to a record below. Missing time is never assumed to be live or down.</p>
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
            <a href={entry.website_url} target="_blank" rel="noreferrer" className="mt-1 block truncate text-xs text-cyan-300 hover:underline">{entry.website_url}</a>
            <p className="mt-2 text-xs text-slate-500">{displayDate(entry.starts_at)} — {displayDate(entry.ends_at)}</p>
          </div>
          <div className="flex gap-2">
            <button type="button" onClick={() => setBackfillId(backfillId === entry.id ? "" : entry.id)} disabled={busy} className="flex items-center gap-1.5 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300 disabled:opacity-50"><RotateCcw size={13} />Add previous time</button>
            {entry.active && <button type="button" onClick={() => stopEntry(entry)} disabled={busy} className="flex items-center gap-1.5 rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 hover:border-amber-500/40 hover:text-amber-300 disabled:opacity-50"><Square size={12} />Stop</button>}
            <button type="button" onClick={() => deleteEntry(entry)} disabled={busy} aria-label={`Delete ${entry.website_name} billing`} className="rounded-lg border border-[#303747] p-2 text-slate-500 hover:border-rose-500/40 hover:text-rose-300 disabled:opacity-50"><Trash2 size={14} /></button>
          </div>
        </div>
        <div className="mt-4 grid gap-3 sm:grid-cols-4">
          <div className="rounded-lg border border-[#232834] bg-[#0d1015] p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Live time</p><p className="mt-1 font-mono text-lg text-emerald-300">{entry.live_hours.toFixed(2)} h</p></div>
          <div className="rounded-lg border border-[#232834] bg-[#0d1015] p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Downtime</p><p className="mt-1 font-mono text-lg text-rose-300">{entry.downtime_hours.toFixed(2)} h</p></div>
          <div className="rounded-lg border border-[#232834] bg-[#0d1015] p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Hourly rate</p><p className="mt-1 font-mono text-lg text-slate-200">{displayCurrency(entry.hourly_rate, entry.currency)} / h</p></div>
          <div className="rounded-lg border border-cyan-500/20 bg-cyan-500/5 p-3"><p className="text-[10px] uppercase tracking-wide text-slate-500">Estimated payable</p><p className="mt-1 font-mono text-lg text-cyan-200">{displayCurrency(entry.amount, entry.currency)}</p></div>
        </div>
        {backfillId === entry.id && <form onSubmit={(event) => addPreviousValues(event, entry.id)} className="mt-4 flex flex-wrap items-end gap-3 rounded-lg border border-[#232834] bg-[#0d1015] p-3">
          <label className="text-xs text-slate-400">Previous live hours
            <input type="number" min="0" step="0.01" value={previousLiveHours} onChange={(event) => setPreviousLiveHours(event.target.value)} className="mt-1 block w-40 rounded-lg border border-[#303747] bg-[#090b0e] px-3 py-2 text-sm text-slate-200" />
          </label>
          <label className="text-xs text-slate-400">Previous downtime hours
            <input type="number" min="0" step="0.01" value={previousDowntimeHours} onChange={(event) => setPreviousDowntimeHours(event.target.value)} className="mt-1 block w-40 rounded-lg border border-[#303747] bg-[#090b0e] px-3 py-2 text-sm text-slate-200" />
          </label>
          <button type="submit" disabled={busy} className="rounded-lg bg-cyan-400 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-cyan-300 disabled:opacity-50">Add to totals</button>
        </form>}
      </article>)}
    </section>
  </div>;
}
