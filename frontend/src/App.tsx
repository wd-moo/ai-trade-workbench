import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import Layout from "./components/Layout";
import CrmPipelinePage from "./pages/CrmPipelinePage";
import FollowupsPage from "./pages/FollowupsPage";
import InquiryQuotePage from "./pages/InquiryQuotePage";
import LeadPoolPage from "./pages/LeadPoolPage";
import OverviewPage from "./pages/OverviewPage";
import PipelinePage from "./pages/PipelinePage";
import ReviewPage from "./pages/ReviewPage";
import SamplesPage from "./pages/SamplesPage";
import SettingsPage from "./pages/SettingsPage";

function RedirectToProfilesTab() {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  params.set("tab", "profiles");
  return <Navigate to={`/pipeline?${params.toString()}`} replace />;
}

function RedirectToCrmSuppression() {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  params.set("tab", "suppression");
  return <Navigate to={`/crm?${params.toString()}`} replace />;
}

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<Navigate to="/overview" replace />} />
        <Route path="/overview" element={<OverviewPage />} />
        <Route path="/pipeline" element={<PipelinePage />} />
        <Route path="/acquire" element={<Navigate to="/pipeline" replace />} />
        <Route path="/profiles" element={<RedirectToProfilesTab />} />
        <Route path="/leads" element={<LeadPoolPage />} />
        <Route path="/peer-review" element={<Navigate to="/leads?tab=peer" replace />} />
        <Route path="/contacts" element={<Navigate to="/leads?tab=clean" replace />} />
        <Route path="/research" element={<Navigate to="/leads?tab=research" replace />} />
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/outreach" element={<Navigate to="/review" replace />} />
        <Route path="/crm" element={<CrmPipelinePage />} />
        <Route path="/crm/suppression" element={<RedirectToCrmSuppression />} />
        <Route path="/suppression" element={<RedirectToCrmSuppression />} />
        <Route path="/samples" element={<SamplesPage />} />
        <Route path="/followups" element={<FollowupsPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/inquiries" element={<InquiryQuotePage />} />
        <Route path="/quotes" element={<InquiryQuotePage />} />
      </Route>
    </Routes>
  );
}
