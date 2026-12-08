import { useState } from "react";
import { Toaster } from "./components/ui/sonner";
import { usePoll } from "./lib/api";
import { FleetHeader } from "./components/FleetHeader";
import { KpiStrip } from "./components/KpiStrip";
import { ServerLoadChart } from "./components/ServerLoadChart";
import { VisitorCharts } from "./components/VisitorCharts";
import { ContainersTable } from "./components/ContainersTable";
import { TrafficSection } from "./components/TrafficSection";
import { SetupPanel } from "./components/SetupPanel";
import { SourcesStrip } from "./components/SourcesStrip";
import { AlertsPanel } from "./components/AlertsPanel";
import { InfrastructurePanel } from "./components/InfrastructurePanel";
import { WebsiteBillingPanel } from "./components/WebsiteBillingPanel";
import { DomainRenewalPanel } from "./components/DomainRenewalPanel";

export default function App() {
  const [tab, setTab] = useState("overview");
  const [overview, refreshOverview] = usePoll("/overview", 5000);
  const [containers, refreshContainers] = usePoll("/containers", 5000);
  const [sources, refreshSources] = usePoll("/sources", 5000);
  const refresh = () => { refreshOverview(); refreshContainers(); refreshSources(); };

  return (
    <div className="light min-h-screen bg-slate-50 text-stone-700 grid-bg">
      <FleetHeader tab={tab} setTab={setTab} overview={overview} onRefresh={refresh} />
      <main className="max-w-[1600px] mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
        {tab === "overview" && (
          <>
            <KpiStrip overview={overview} />
            <SourcesStrip sources={sources} />
            <ServerLoadChart sources={sources} />
            <VisitorCharts />
          </>
        )}
        {tab === "infrastructure" && (
          <InfrastructurePanel
            sources={sources}
            overview={overview}
            containers={containers}
            onNavigate={setTab}
          />
        )}
        {tab === "containers" && <ContainersTable containers={containers} onRefresh={refresh} />}
        {tab === "traffic" && <TrafficSection />}
        {tab === "alerts" && <AlertsPanel />}
        {tab === "billing" && <WebsiteBillingPanel />}
        {tab === "domains" && <DomainRenewalPanel />}
        {tab === "setup" && <SetupPanel sources={sources} onChange={refreshSources} />}
      </main>
      <Toaster theme="light" />
    </div>
  );
}
