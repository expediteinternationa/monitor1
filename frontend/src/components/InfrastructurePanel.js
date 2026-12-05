import { Activity, ArrowRight, CircleHelp, Cpu, HardDrive, LockKeyhole, Shield, ShieldAlert, Server, Wifi, WifiOff } from "lucide-react";
import { fmtDuration, fmtTime, usePoll } from "../lib/api";

function StateBadge({ children, tone = "neutral" }) {
  const tones = {
    neutral: "border-stone-300 bg-stone-100 text-stone-600",
    good: "border-emerald-500/25 bg-emerald-500/10 text-emerald-700",
    waiting: "border-amber-500/25 bg-amber-500/10 text-amber-800",
  };
  return <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium ${tones[tone]}`}>{children}</span>;
}

function RequirementCard({ icon: Icon, title, description, needs, testId }) {
  return (
    <article className="rounded-lg border border-[#eadfce] bg-[#fffdfa] p-4" data-testid={testId}>
      <div className="flex items-start gap-3">
        <div className="rounded-lg border border-amber-600/15 bg-amber-600/10 p-2 text-amber-700"><Icon size={17} /></div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-stone-800">{title}</h3>
            <StateBadge tone="waiting">Setup required</StateBadge>
          </div>
          <p className="mt-2 text-xs leading-5 text-stone-600">{description}</p>
          <p className="mt-3 border-t border-[#f3eadc] pt-3 font-mono text-[10px] leading-5 text-stone-500">{needs}</p>
        </div>
      </div>
    </article>
  );
}

function HostCard({ source }) {
  const host = source.host || {};
  const online = Boolean(source.online);
  const Icon = online ? Wifi : WifiOff;
  const cpu = Number.isFinite(Number(host.cpu)) ? `${Number(host.cpu).toFixed(1)}%` : "Not reported";
  const memory = Number.isFinite(Number(host.mem_pct)) ? `${Number(host.mem_pct).toFixed(1)}%` : "Not reported";
  return (
    <article className="rounded-lg border border-[#eadfce] bg-[#fffdfa] p-4" data-testid={`infra-host-${source.id}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <div className="rounded-lg bg-stone-100 p-2 text-stone-600"><Server size={17} /></div>
          <div className="min-w-0">
            <h3 className="truncate text-sm font-semibold text-stone-800">{source.name}</h3>
            <p className="mt-0.5 font-mono text-[10px] uppercase tracking-wider text-stone-500">{source.kind || "host"}</p>
          </div>
        </div>
        <StateBadge tone={online ? "good" : "neutral"}><Icon size={12} />{online ? "Online" : "Offline"}</StateBadge>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3">
        <div className="rounded-md bg-[#f8f3eb] p-3">
          <p className="flex items-center gap-1.5 text-[10px] font-mono uppercase tracking-wider text-stone-500"><Cpu size={12} />CPU</p>
          <p className="mt-1 font-mono text-sm font-semibold text-stone-800">{cpu}</p>
        </div>
        <div className="rounded-md bg-[#f8f3eb] p-3">
          <p className="flex items-center gap-1.5 text-[10px] font-mono uppercase tracking-wider text-stone-500"><HardDrive size={12} />Memory</p>
          <p className="mt-1 font-mono text-sm font-semibold text-stone-800">{memory}</p>
        </div>
      </div>
      <p className="mt-3 text-[10px] text-stone-500">Last telemetry: {source.last_seen ? fmtTime(source.last_seen) : "Not available"}</p>
    </article>
  );
}

export function InfrastructurePanel({ sources, overview, containers, onNavigate }) {
  const [sessions] = usePoll("/traffic/sessions", 5000);
  const rows = Array.isArray(sources) ? sources : [];
  const dockerRows = Array.isArray(containers) ? containers : [];
  const sessionRows = Array.isArray(sessions) ? sessions : [];
  const online = rows.filter((source) => source.online).length;
  const running = dockerRows.filter((container) => container.state === "running").length;
  const siteGroups = new Map();
  const allVisitors = new Set();
  for (const session of sessionRows) {
    const site = session.site || "Unknown site";
    const page = session.page || "/";
    const visitorId = session.visitor_id || session.session_id;
    allVisitors.add(visitorId);
    let siteGroup = siteGroups.get(site);
    if (!siteGroup) {
      siteGroup = { site, visitors: new Set(), sessions: 0, pages: new Map() };
      siteGroups.set(site, siteGroup);
    }
    siteGroup.sessions += 1;
    siteGroup.visitors.add(visitorId);
    let pageGroup = siteGroup.pages.get(page);
    if (!pageGroup) {
      pageGroup = { page, title: session.title, visitors: new Set(), sessions: 0 };
      siteGroup.pages.set(page, pageGroup);
    }
    pageGroup.sessions += 1;
    pageGroup.visitors.add(visitorId);
    if (!pageGroup.title && session.title) pageGroup.title = session.title;
  }
  const liveSites = Array.from(siteGroups.values()).map((site) => ({
    ...site,
    pages: Array.from(site.pages.values()).sort((a, b) => b.sessions - a.sessions),
  })).sort((a, b) => b.sessions - a.sessions);
  const liveViewerCount = allVisitors.size;
  const lastSeen = rows.reduce((latest, source) => {
    if (!source.last_seen) return latest;
    return !latest || new Date(source.last_seen) > new Date(latest) ? source.last_seen : latest;
  }, null);

  return (
    <div className="space-y-6" data-testid="infrastructure-page">
      <section className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-amber-700">Operations / Infrastructure</p>
          <h1 className="mt-1 font-display text-3xl font-bold tracking-tight text-stone-900 sm:text-4xl">Infrastructure command center</h1>
          <p className="mt-2 max-w-3xl text-sm leading-6 text-stone-600">Monitor your GCP virtual machines, Docker workloads, websites, certificates, and firewall posture from one place.</p>
        </div>
        <StateBadge tone={online ? "good" : "waiting"}><Activity size={12} />{online} of {rows.length} sources reporting</StateBadge>
      </section>

      <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5" aria-label="Infrastructure summary">
        <article className="panel p-4" data-testid="infra-kpi-vms"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">VM / data sources</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{rows.length}</p><p className="mt-1 text-xs text-stone-500">{online} online</p></article>
        <article className="panel p-4" data-testid="infra-kpi-containers"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">Docker containers</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{overview?.containers ?? "—"}</p><p className="mt-1 text-xs text-stone-500">{running} running</p></article>
        <article className="panel p-4" data-testid="infra-kpi-websites"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">Live websites</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{liveSites.length}</p><p className="mt-1 text-xs text-stone-500">With active sessions</p></article>
        <article className="panel p-4" data-testid="infra-kpi-live-viewers"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">Live viewers</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{liveViewerCount}</p><p className="mt-1 text-xs text-stone-500">Unique active visitors</p></article>
        <article className="panel p-4" data-testid="infra-kpi-active-sessions"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">Active sessions</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{sessionRows.length}</p><p className="mt-1 text-xs text-stone-500">Across all websites</p></article>
      </section>

      <section className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div><h2 className="font-display text-xl font-semibold text-stone-900">VM and host telemetry</h2><p className="mt-1 text-xs text-stone-500">Current sources available to this dashboard</p></div>
          {lastSeen && <p className="font-mono text-[10px] text-stone-500">Latest report {fmtDuration(lastSeen)} ago</p>}
        </div>
        {rows.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{rows.map((source) => <HostCard key={source.id} source={source} />)}</div> : (
          <div className="panel flex flex-col items-center px-5 py-10 text-center">
            <Server size={22} className="text-stone-400" />
            <p className="mt-3 text-sm font-medium text-stone-700">No host telemetry received</p>
            <p className="mt-1 max-w-lg text-xs leading-5 text-stone-500">Connect the dashboard VM or install the read-only monitoring agent on each GCP VM to report CPU, memory, uptime, disk, Docker, and service health.</p>
            <button type="button" onClick={() => onNavigate("setup")} className="mt-4 inline-flex items-center gap-2 rounded-lg border border-amber-700/25 bg-amber-700/5 px-3 py-2 text-xs font-medium text-amber-800 transition hover:bg-amber-700/10" data-testid="btn-infra-open-setup">Open setup <ArrowRight size={14} /></button>
          </div>
        )}
      </section>

      <section className="space-y-3" data-testid="infra-live-website-activity">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div><h2 className="font-display text-xl font-semibold text-stone-900">Live viewers by website</h2><p className="mt-1 text-xs text-stone-500">Current page and active-session counts, refreshed every 5 seconds</p></div>
          <p className="font-mono text-[10px] text-stone-500">Live viewer = unique active visitor</p>
        </div>
        {liveSites.length ? <div className="grid gap-3 xl:grid-cols-2">
          {liveSites.map((site) => <article key={site.site} className="panel overflow-hidden" data-testid={`infra-live-site-${site.site}`}>
            <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[#eadfce] px-4 py-3">
              <div className="min-w-0"><h3 className="truncate text-sm font-semibold text-stone-800">{site.site}</h3><p className="mt-0.5 text-[10px] text-stone-500">{site.pages.length} active {site.pages.length === 1 ? "page" : "pages"}</p></div>
              <div className="flex gap-2">
                <StateBadge tone="good">{site.visitors.size} viewers</StateBadge>
                <StateBadge>{site.sessions} sessions</StateBadge>
              </div>
            </header>
            <div className="divide-y divide-[#f3eadc]">
              {site.pages.map((page) => <div key={page.page} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3" data-testid="infra-live-page-row">
                <div className="min-w-0"><p className="truncate text-xs font-medium text-stone-700">{page.title || page.page}</p><p className="mt-1 truncate font-mono text-[10px] text-stone-500">{site.site}{page.page.startsWith("/") ? page.page : `/${page.page}`}</p></div>
                <div className="flex shrink-0 gap-2 font-mono text-[10px]">
                  <span className="rounded-md bg-emerald-500/10 px-2 py-1 text-emerald-700">{page.visitors.size} viewers</span>
                  <span className="rounded-md bg-stone-100 px-2 py-1 text-stone-600">{page.sessions} sessions</span>
                </div>
              </div>)}
            </div>
          </article>)}
        </div> : <div className="panel px-5 py-8 text-center" data-testid="infra-live-website-empty">
          <p className="text-sm font-medium text-stone-700">No active website sessions right now</p>
          <p className="mt-1 text-xs text-stone-500">Once a webpage tracking snippet is installed, each active website and its open pages will appear here.</p>
        </div>}
      </section>

      <section className="space-y-3">
        <div><h2 className="font-display text-xl font-semibold text-stone-900">Websites, certificates, and firewall</h2><p className="mt-1 text-xs text-stone-500">These checks need their respective monitoring integrations before results can be reported.</p></div>
        <div className="grid gap-3 xl:grid-cols-3">
          <RequirementCard icon={Activity} title="Website availability" description="HTTP status, response time, and last-check timestamp for each URL." needs="Requires a configured list of website URLs and an HTTP probe on the monitoring VM." testId="infra-websites-unconfigured" />
          <RequirementCard icon={LockKeyhole} title="TLS certificates" description="Certificate validity, issuer, expiry date, and days remaining." needs="Requires HTTPS probes for the configured website URLs. No expiry values are fabricated." testId="infra-certificates-unconfigured" />
          <RequirementCard icon={Shield} title="Firewall posture" description="Linux firewall status plus GCP VPC firewall rules." needs="Requires a read-only VM agent for Linux rules and least-privilege GCP IAM access for VPC rules." testId="infra-firewall-unconfigured" />
        </div>
      </section>

      <section className="panel p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className="rounded-lg bg-stone-100 p-2 text-stone-600"><ShieldAlert size={18} /></div>
            <div><h2 className="font-display text-xl font-semibold text-stone-900">Connection model</h2><p className="mt-1 max-w-3xl text-sm leading-6 text-stone-600">Use a read-only outbound agent on the production and non-production VMs. It reports to the dashboard over HTTPS, so inbound SSH and stored VM passwords are not required. Internal IPs are only needed if you choose a network-based check that cannot use an agent.</p></div>
          </div>
          <button type="button" onClick={() => onNavigate("setup")} className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-[#eadfce] bg-[#fffdfa] px-3 py-2 text-xs font-medium text-stone-700 transition hover:bg-[#f8f3eb]" data-testid="btn-infra-setup">Review setup <ArrowRight size={14} /></button>
        </div>
        <div className="mt-4 flex items-start gap-2 rounded-md border border-amber-700/15 bg-amber-700/5 p-3 text-xs leading-5 text-stone-600">
          <CircleHelp size={15} className="mt-0.5 shrink-0 text-amber-700" />
          <p>GCP firewall rules are separate from Linux UFW/nftables rules. The GCP view requires a service identity with read-only firewall-list permission; this dashboard does not currently have that connection configured.</p>
        </div>
      </section>
    </div>
  );
}
