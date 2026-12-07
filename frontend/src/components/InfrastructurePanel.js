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

function getWebsitePort(url) {
  try {
    const parsed = new URL(url);
    const port = parsed.port || (parsed.protocol === "https:" ? "443" : "80");
    return { port, protocol: parsed.protocol === "https:" ? "HTTPS" : "HTTP" };
  } catch {
    return null;
  }
}

function firewallAccessDetails(rule) {
  const describe = (label, entries) => (entries || []).map((entry) => {
    const protocol = String(entry.IPProtocol || "all").toUpperCase();
    const ports = Array.isArray(entry.ports) && entry.ports.length ? entry.ports.join(", ") : null;
    const access = ports ? `${protocol}: ${ports}` : protocol === "ALL" ? "All protocols / ports" : `${protocol}: all ports`;
    return `${label} ${access}`;
  });
  const details = [
    ...describe("Allow", rule.allowed),
    ...describe("Deny", rule.denied),
  ];
  return details.length ? details.join(" · ") : "No protocol or port details";
}

function CertificateDetails({ site }) {
  const certificate = site.check.tls;
  const expiry = certificate.expires_at ? new Date(certificate.expires_at) : null;
  const expiryText = expiry && !Number.isNaN(expiry.getTime())
    ? expiry.toLocaleString()
    : certificate.expires_at || "Unknown";
  const fields = [
    ["Status", certificate.valid ? "Valid" : "Expired"],
    ["Issuer", certificate.issuer || "Unknown"],
    ["Subject", certificate.subject || "Unknown"],
    ["Expiry date", expiryText],
    ["Remaining validity", certificate.days_remaining == null ? "Unknown" : `${certificate.days_remaining} days`],
  ];
  return (
    <div className="rounded-md border border-[#f3eadc] bg-[#fffdfa] p-3" data-testid={`infra-certificate-${site.id}`}>
      <div className="min-w-0">
        <p className="truncate text-xs font-semibold text-stone-800">{site.name}</p>
        <p className="mt-0.5 truncate font-mono text-[10px] text-stone-500">{site.url}</p>
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2">
        {fields.map(([label, value]) => <div key={label} className="min-w-0">
          <dt className="text-[9px] uppercase tracking-wide text-stone-500">{label}</dt>
          <dd className="mt-0.5 break-words text-[11px] text-stone-700">{value}</dd>
        </div>)}
      </dl>
    </div>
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

function GcpVmCard({ instance, telemetry }) {
  const telemetryOnline = Boolean(telemetry?.online);
  const host = telemetryOnline ? telemetry?.host || {} : {};
  const running = instance.status === "RUNNING";
  const missingMetrics = telemetry ? "Agent offline" : "Agent required";
  const cpu = host.cpu == null ? missingMetrics : `${Number(host.cpu).toFixed(1)}%`;
  const memory = host.mem_pct == null ? missingMetrics : `${Number(host.mem_pct).toFixed(1)}%`;
  const environment = instance.labels?.environment || instance.labels?.env;
  return (
    <article className="rounded-lg border border-[#eadfce] bg-[#fffdfa] p-4" data-testid={`infra-gcp-vm-${instance.name}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <div className="rounded-lg bg-stone-100 p-2 text-stone-600"><Server size={17} /></div>
          <div className="min-w-0">
            <h3 className="truncate text-sm font-semibold text-stone-800">{instance.name}</h3>
            <p className="mt-0.5 truncate font-mono text-[10px] uppercase tracking-wider text-stone-500">{environment || instance.machine_type || "Compute Engine VM"}</p>
          </div>
        </div>
        <StateBadge tone={running ? "good" : "neutral"}>{instance.status}</StateBadge>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3">
        <div className="rounded-md bg-[#f8f3eb] p-3">
          <p className="flex items-center gap-1.5 text-[10px] font-mono uppercase tracking-wider text-stone-500"><Cpu size={12} />CPU</p>
          <p className="mt-1 truncate font-mono text-sm font-semibold text-stone-800">{cpu}</p>
        </div>
        <div className="rounded-md bg-[#f8f3eb] p-3">
          <p className="flex items-center gap-1.5 text-[10px] font-mono uppercase tracking-wider text-stone-500"><HardDrive size={12} />Memory</p>
          <p className="mt-1 truncate font-mono text-sm font-semibold text-stone-800">{memory}</p>
        </div>
      </div>
      <div className="mt-3 space-y-1 font-mono text-[10px] text-stone-500">
        <p>Zone: {instance.zone || "Unknown"}</p>
        <p>Internal: {instance.internal_ip || "—"} <span className="px-1">·</span> External: {instance.external_ip || "—"}</p>
        {!telemetryOnline && running && <p className="text-amber-700">{telemetry ? "Agent is offline. Check its service and network access." : "Register this VM in Setup and install its agent."}</p>}
      </div>
    </article>
  );
}

export function InfrastructurePanel({ sources, overview, containers, onNavigate }) {
  const [sessions] = usePoll("/traffic/sessions", 5000);
  const [gcpInventory] = usePoll("/gcp/instances", 60_000);
  const [gcpFirewalls] = usePoll("/gcp/firewalls", 60_000);
  const [websiteChecks] = usePoll("/sites", 60_000);
  const rows = Array.isArray(sources) ? sources : [];
  const dockerRows = Array.isArray(containers) ? containers : [];
  const containersLoaded = Array.isArray(containers);
  const gcpInstances = Array.isArray(gcpInventory?.instances) ? gcpInventory.instances : [];
  const gcpInventoryAvailable = gcpInventory?.available === true;
  const gcpFirewallAvailable = gcpFirewalls?.available === true;
  const gcpFirewallRules = Array.isArray(gcpFirewalls?.rules) ? gcpFirewalls.rules : [];
  const sessionRows = Array.isArray(sessions) ? sessions : [];
  const monitoredSites = Array.isArray(websiteChecks) ? websiteChecks : [];
  const tlsChecks = monitoredSites.filter((site) => site.check?.tls);
  const websitePorts = Array.from(new Map(monitoredSites.map((site) => {
    const endpoint = getWebsitePort(site.url);
    return endpoint ? [`${endpoint.port}/${endpoint.protocol}`, endpoint] : null;
  }).filter(Boolean)).values()).sort((left, right) => Number(left.port) - Number(right.port));
  const activeIngressRules = gcpFirewallRules.filter((rule) => rule.direction === "INGRESS" && !rule.disabled);
  const tlsValid = tlsChecks.filter((site) => site.check.tls.valid).length;
  const online = rows.filter((source) => source.online).length;
  const runningVms = gcpInstances.filter((instance) => instance.status === "RUNNING").length;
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
          <h1 className="mt-1 font-display text-xl font-bold tracking-wide text-stone-900">Infrastructure command center</h1>
          <p className="mt-2 max-w-3xl text-sm leading-6 text-stone-600">Monitor your GCP virtual machines, Docker workloads, websites, certificates, and firewall posture from one place.</p>
        </div>
        <StateBadge tone={online ? "good" : "waiting"}><Activity size={12} />{online} of {rows.length} sources reporting</StateBadge>
      </section>

      <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5" aria-label="Infrastructure summary">
        <article className="panel p-4" data-testid="infra-kpi-vms"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">GCP VMs</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{gcpInventoryAvailable ? gcpInstances.length : "—"}</p><p className="mt-1 text-xs text-stone-500">{gcpInventoryAvailable ? `${runningVms} running` : gcpInventory?.error ? "Inventory unavailable" : "Loading inventory"}</p></article>
        <article className="panel p-4" data-testid="infra-kpi-containers"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">Docker containers</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{containersLoaded ? dockerRows.length : "—"}</p><p className="mt-1 text-xs text-stone-500">{containersLoaded ? `${running} running · ${dockerRows.length - running} stopped` : "Loading container status"}</p></article>
        <article className="panel p-4" data-testid="infra-kpi-websites"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">Live websites</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{liveSites.length}</p><p className="mt-1 text-xs text-stone-500">With active sessions</p></article>
        <article className="panel p-4" data-testid="infra-kpi-live-viewers"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">Live viewers</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{liveViewerCount}</p><p className="mt-1 text-xs text-stone-500">Unique active visitors</p></article>
        <article className="panel p-4" data-testid="infra-kpi-active-sessions"><p className="font-mono text-[10px] uppercase tracking-wider text-stone-500">Active sessions</p><p className="mt-2 font-mono text-2xl font-semibold text-stone-900">{sessionRows.length}</p><p className="mt-1 text-xs text-stone-500">Across all websites</p></article>
      </section>

      <section className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div><h2 className="font-display text-xl font-semibold text-stone-900">GCP virtual machines</h2><p className="mt-1 text-xs text-stone-500">Project inventory auto-refreshes every 60 seconds</p></div>
          {lastSeen && <p className="font-mono text-[10px] text-stone-500">Latest report {fmtDuration(lastSeen)} ago</p>}
        </div>
        {gcpInventoryAvailable ? (
          gcpInstances.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{gcpInstances.map((instance) => {
            const telemetry = rows.find((source) => source.name?.toLowerCase() === instance.name.toLowerCase());
            return <GcpVmCard key={instance.id} instance={instance} telemetry={telemetry} />;
          })}</div> : <div className="panel px-5 py-8 text-center text-sm text-stone-500">No Compute Engine VMs were found in project {gcpInventory.project}.</div>
        ) : (
          <div className="panel space-y-3 p-5" data-testid="infra-gcp-inventory-error">
            <div className="flex items-start gap-3">
              <CircleHelp size={18} className="mt-0.5 shrink-0 text-amber-700" />
              <div><p className="text-sm font-medium text-stone-800">{gcpInventory ? "GCP VM inventory is unavailable" : "Loading GCP VM inventory"}</p>
                <p className="mt-1 text-xs leading-5 text-stone-600">{gcpInventory?.error || "Waiting for the GCP Compute Engine API."}</p>
                <p className="mt-2 text-xs leading-5 text-stone-500">Attach a VM service account with the <code className="font-mono">compute.instances.list</code> permission, enable the Compute Engine API, and allow the VM's cloud-platform OAuth scope.</p>
              </div>
            </div>
            {rows.length > 0 && <div className="grid gap-3 border-t border-[#f3eadc] pt-3 md:grid-cols-2 xl:grid-cols-3">{rows.map((source) => <HostCard key={source.id} source={source} />)}</div>}
            <button type="button" onClick={() => onNavigate("setup")} className="inline-flex items-center gap-2 rounded-lg border border-amber-700/25 bg-amber-700/5 px-3 py-2 text-xs font-medium text-amber-800 transition hover:bg-amber-700/10" data-testid="btn-infra-open-setup">Open setup <ArrowRight size={14} /></button>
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
        <div><h2 className="font-display text-xl font-semibold text-stone-900">Websites, certificates, and firewall</h2><p className="mt-1 text-xs text-stone-500">Website, TLS, GCP firewall, and page analytics status from live integrations.</p></div>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {monitoredSites.map((site) => <article key={site.id} className="panel p-4" data-testid={`infra-website-check-${site.id}`}>
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0"><h3 className="truncate text-sm font-semibold text-stone-800">{site.name}</h3><p className="mt-1 truncate font-mono text-[10px] text-stone-500">{site.url}</p></div>
              <StateBadge tone={site.check?.up ? "good" : site.check ? "waiting" : "neutral"}>{site.check ? (site.check.up ? "UP" : "DOWN") : "Checking"}</StateBadge>
            </div>
            <p className="mt-3 text-xs text-stone-600">{site.check?.status_code ? `HTTP ${site.check.status_code}` : site.check?.error || "Waiting for first check"}{site.check?.latency_ms != null ? ` · ${site.check.latency_ms} ms` : ""}</p>
            {site.check?.tls && <p className="mt-2 text-[10px] text-stone-500">TLS: {site.check.tls.valid ? "Valid" : "Expired"} · {site.check.tls.issuer} · {site.check.tls.days_remaining} days remaining</p>}
            <p className="mt-1 text-[10px] text-stone-500">Last check: {site.check?.checked_at ? fmtDuration(site.check.checked_at) + " ago" : "Not checked yet"}</p>
          </article>)}
          {!monitoredSites.length && <RequirementCard icon={Activity} title="Website availability" description="Monitor public HTTP(S) page response and status once per minute." needs="Add public page URLs in Setup. Private URLs and nonstandard ports are rejected." testId="infra-websites-unconfigured" />}
          {tlsChecks.length ? <article className="rounded-lg border border-[#eadfce] bg-[#fffdfa] p-4" data-testid="infra-certificates-status">
            <div className="flex items-start gap-3"><div className="rounded-lg border border-emerald-600/15 bg-emerald-600/10 p-2 text-emerald-700"><LockKeyhole size={17} /></div><div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-semibold text-stone-800">TLS certificates</h3><StateBadge tone={tlsValid === tlsChecks.length ? "good" : "waiting"}>{tlsValid}/{tlsChecks.length} valid</StateBadge></div>
              <div className="mt-3 space-y-3">{tlsChecks.map((site) => <CertificateDetails key={site.id} site={site} />)}</div>
            </div></div>
          </article> : <RequirementCard icon={LockKeyhole} title="TLS certificates" description="Certificate validity, issuer, expiry date, and days remaining." needs="Add an HTTPS website check to report certificate data." testId="infra-certificates-unconfigured" />}
          {gcpFirewallAvailable ? <article className="rounded-lg border border-[#eadfce] bg-[#fffdfa] p-4" data-testid="infra-firewall-status">
            <div className="flex items-start gap-3"><div className="rounded-lg border border-emerald-600/15 bg-emerald-600/10 p-2 text-emerald-700"><Shield size={17} /></div><div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-semibold text-stone-800">GCP firewall posture</h3><StateBadge tone="good">{gcpFirewallRules.filter((rule) => !rule.disabled).length} active rules</StateBadge></div>
              <p className="mt-2 text-[10px] leading-5 text-stone-600">Website check ports: {websitePorts.length ? websitePorts.map((endpoint) => `${endpoint.port} (${endpoint.protocol})`).join(", ") : "No website checks configured"}</p>
              <div className="mt-2 max-h-48 space-y-2 overflow-y-auto text-[10px] leading-5 text-stone-600">
                {activeIngressRules.map((rule) => <div key={rule.id} className="border-t border-[#f3eadc] pt-1.5">
                  <p className="font-medium text-stone-700">{rule.priority} · {rule.name}</p>
                  <p className="break-words">Source: {rule.source_ranges.join(", ") || "No source range"}</p>
                  <p className="break-words">{firewallAccessDetails(rule)}</p>
                </div>)}
                {!activeIngressRules.length && <p>No active ingress rules.</p>}
              </div>
            </div></div>
          </article> : <RequirementCard icon={Shield} title="Firewall posture" description="GCP VPC firewall rules from the Compute Engine API." needs={gcpFirewalls?.error || "Waiting for GCP firewall inventory."} testId="infra-firewall-unconfigured" />}
        </div>
      </section>

      <section className="panel p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className="rounded-lg bg-stone-100 p-2 text-stone-600"><ShieldAlert size={18} /></div>
            <div><h2 className="font-display text-xl font-semibold text-stone-900">Connection model</h2><p className="mt-1 max-w-3xl text-sm leading-6 text-stone-600">Each VM agent reports over HTTPS and accepts only start, stop, restart, and log requests. Because container control requires Docker socket access, the agent is highly privileged. Keep tokens secret and restrict dashboard ingress; no inbound SSH is required.</p></div>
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
