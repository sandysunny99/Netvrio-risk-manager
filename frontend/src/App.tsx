import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import AuthGate from "./components/AuthGate";
import MainLayout from "./layouts/MainLayout";
import LiveOperations from "./pages/LiveOperations";
import ThreatIntel from "./pages/ThreatIntel";
import SystemHealth from "./pages/SystemHealth";
import AuditViewer from "./pages/AuditViewer";
import Overview from "./pages/Overview";
import Investigations from "./pages/Investigations";
import AgenticIntelligence from "./pages/AgenticIntelligence";
import RelationshipGraph from "./pages/RelationshipGraph";
import CredentialProtection from "./pages/CredentialProtection";

// Routes intentionally avoid the API prefixes (/health, /audit, /live, /intel, /webhooks) so the
// backend can serve this SPA from the same origin.
function App() {
  return (
    <BrowserRouter>
      <AuthGate>
        <Routes>
          <Route path="/" element={<MainLayout />}>
            <Route index element={<LiveOperations />} />
            <Route path="overview" element={<Overview />} />
            <Route path="investigations" element={<Investigations />} />
            <Route path="agentic" element={<AgenticIntelligence />} />
            <Route path="network" element={<RelationshipGraph />} />
            <Route path="credentials" element={<CredentialProtection />} />
            <Route path="threats" element={<ThreatIntel />} />
            <Route path="ledger" element={<AuditViewer />} />
            <Route path="integrations" element={<SystemHealth />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </AuthGate>
    </BrowserRouter>
  );
}

export default App;
