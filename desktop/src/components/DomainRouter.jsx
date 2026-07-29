import AssistantDomain from "./domains/AssistantDomain.jsx";
import AutomationDomain from "./domains/AutomationDomain.jsx";
import EventBusDomain from "./domains/EventBusDomain.jsx";
import LogsDomain from "./domains/LogsDomain.jsx";
import MemoryDomain from "./domains/MemoryDomain.jsx";
import OverviewDomain from "./domains/OverviewDomain.jsx";
import PersonaDomain from "./domains/PersonaDomain.jsx";
import ProceduresDomain from "./domains/ProceduresDomain.jsx";
import VoiceDomain from "./domains/VoiceDomain.jsx";

function DomainRouter({ activeDomain, domains, compact = false }) {
  switch (activeDomain) {
    case "overview":
      return <OverviewDomain {...domains.overview} />;
    case "assistant":
      return <AssistantDomain {...domains.assistant} compact={compact} />;
    case "automation":
      return <AutomationDomain {...domains.automation} />;
    case "event_bus":
      return <EventBusDomain {...domains.eventBus} />;
    case "persona":
      return <PersonaDomain {...domains.persona} />;
    case "memory":
      return <MemoryDomain {...domains.memory} />;
    case "procedures":
      return <ProceduresDomain {...domains.procedures} />;
    case "logs":
      return <LogsDomain {...domains.logs} />;
    case "voice":
      return <VoiceDomain />;
    default:
      return null;
  }
}

export default DomainRouter;
