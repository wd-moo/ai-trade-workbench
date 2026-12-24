import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import LeadsPage from "./pages/LeadsPage";
import InquiryQuotePage from "./pages/InquiryQuotePage";
import OverviewPage from "./pages/OverviewPage";
import PipelinePage from "./pages/PipelinePage";
import ProfilesPage from "./pages/ProfilesPage";
import ResearchPage from "./pages/ResearchPage";
import ReviewPage from "./pages/ReviewPage";
import SettingsPage from "./pages/SettingsPage";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<Navigate to="/overview" replace />} />
        <Route path="/overview" element={<OverviewPage />} />
        <Route path="/profiles" element={<ProfilesPage />} />
        <Route path="/pipeline" element={<PipelinePage />} />
        <Route path="/leads" element={<LeadsPage />} />
        <Route path="/contacts" element={<LeadsPage />} />
        <Route path="/research" element={<ResearchPage />} />
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/outreach" element={<ReviewPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/inquiries" element={<InquiryQuotePage />} />
        <Route path="/quotes" element={<InquiryQuotePage />} />
      </Route>
    </Routes>
  );
}
