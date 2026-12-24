import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import CrmPipelinePage from "./pages/CrmPipelinePage";
import LeadsPage from "./pages/LeadsPage";
import InquiryQuotePage from "./pages/InquiryQuotePage";
import PeerReviewPage from "./pages/PeerReviewPage";
import OverviewPage from "./pages/OverviewPage";
import PipelinePage from "./pages/PipelinePage";
import ProfilesPage from "./pages/ProfilesPage";
import ResearchPage from "./pages/ResearchPage";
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
        <Route path="/leads" element={<LeadsPage />} />
        <Route path="/peer-review" element={<PeerReviewPage />} />
        <Route path="/contacts" element={<LeadsPage />} />
        <Route path="/research" element={<ResearchPage />} />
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
