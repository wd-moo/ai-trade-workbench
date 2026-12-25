import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import CrmPipelinePage from "./pages/CrmPipelinePage";
import InquiryQuotePage from "./pages/InquiryQuotePage";
import LeadPoolPage from "./pages/LeadPoolPage";
import OverviewPage from "./pages/OverviewPage";
import PipelinePage from "./pages/PipelinePage";
import ProfilesPage from "./pages/ProfilesPage";
import FollowupsPage from "./pages/FollowupsPage";
import ReviewPage from "./pages/ReviewPage";
import SamplesPage from "./pages/SamplesPage";
import SettingsPage from "./pages/SettingsPage";
import SuppressionPage from "./pages/SuppressionPage";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<Navigate to="/overview" replace />} />
        <Route path="/overview" element={<OverviewPage />} />
        <Route path="/profiles" element={<ProfilesPage />} />
        <Route path="/pipeline" element={<PipelinePage />} />
        <Route path="/acquire" element={<Navigate to="/pipeline" replace />} />
        <Route path="/leads" element={<LeadPoolPage />} />
        <Route path="/peer-review" element={<Navigate to="/leads?tab=peer" replace />} />
        <Route path="/contacts" element={<Navigate to="/leads?tab=clean" replace />} />
        <Route path="/research" element={<Navigate to="/leads?tab=research" replace />} />
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/outreach" element={<ReviewPage />} />
        <Route path="/crm" element={<CrmPipelinePage />} />
        <Route path="/samples" element={<SamplesPage />} />
        <Route path="/followups" element={<FollowupsPage />} />
        <Route path="/suppression" element={<SuppressionPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/inquiries" element={<InquiryQuotePage />} />
        <Route path="/quotes" element={<InquiryQuotePage />} />
      </Route>
    </Routes>
  );
}
