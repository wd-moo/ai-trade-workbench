import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import CrmPipelinePage from "./pages/CrmPipelinePage";
import LeadsPage from "./pages/LeadsPage";
import OverviewPage from "./pages/OverviewPage";
import PipelinePage from "./pages/PipelinePage";
import ProfilesPage from "./pages/ProfilesPage";
import ResearchPage from "./pages/ResearchPage";
import ReviewPage from "./pages/ReviewPage";
import SamplesPage from "./pages/SamplesPage";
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
        <Route path="/crm" element={<CrmPipelinePage />} />
        <Route path="/samples" element={<SamplesPage />} />
        <Route path="/settings" element={<SettingsPage />} />
      </Route>
    </Routes>
  );
}
