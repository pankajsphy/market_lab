import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import AppShell from "./components/shell/AppShell";
import { ToastProvider } from "./components/ui/controls";
import AnalysisPage from "./pages/AnalysisPage";
import ResearchPage from "./pages/ResearchPage";
import StopRiskPage from "./pages/StopRiskPage";
import ForecastsPage from "./pages/ForecastsPage";
import SwingPlansPage from "./pages/SwingPlansPage";
import OptionsPage from "./pages/OptionsPage";
import OptionsSimPage from "./pages/OptionsSimPage";
import OptionsBacktestPage from "./pages/options-backtest/OptionsBacktestPage";
import DashboardPage from "./pages/DashboardPage";
import FullChartPage from "./pages/FullChartPage";
import PortfolioView from "./components/PortfolioView";
import ScreenerPage from "./pages/ScreenerPage";
import TasksPage from "./pages/tasks/TasksPage";
import TaskDetailPage from "./pages/tasks/TaskDetailPage";
import TaskBuilderPage from "./pages/tasks/TaskBuilderPage";
import RunDetailPage, { RunsPage } from "./pages/tasks/RunDetailPage";
import "./App.css";

// Page shell. Navigation is real routing rather than the `activeView`
// ternary this replaced, so pages are linkable and the back button works --
// which matters most inside the dashboard, where each tab is its own URL.
//
// Every page renders inside AppShell (the rail, topbar and status strip),
// except the full-size chart, which opens in its own browser tab and should
// be nothing but the chart.
export default function App() {
  return (
    <BrowserRouter>
      <ToastProvider>
        <Routes>
          <Route path="/chart/:cardId" element={<FullChartPage />} />
          <Route
            path="*"
            element={
              <AppShell>
                <Routes>
                  <Route path="/" element={<Navigate to="/dashboard" replace />} />
                  <Route path="/dashboard" element={<DashboardPage />} />
                  <Route path="/dashboard/:tabId" element={<DashboardPage />} />
                  <Route path="/screener" element={<ScreenerPage />} />
                  <Route path="/portfolio" element={<PortfolioView />} />
                  <Route path="/options" element={<OptionsPage />} />
                  {/* Linked from the Options page rather than a nav item. */}
                  <Route path="/options/sim" element={<OptionsSimPage />} />
                  <Route path="/options/backtest" element={<OptionsBacktestPage />} />
                  <Route path="/research" element={<ResearchPage />} />
                  <Route path="/research/stop-risk" element={<StopRiskPage />} />
                  <Route path="/analysis" element={<AnalysisPage />} />
                  <Route path="/forecasts" element={<ForecastsPage />} />
                  <Route path="/swing" element={<SwingPlansPage />} />
                  <Route path="/tasks" element={<TasksPage />} />
                  <Route path="/tasks/new" element={<TaskBuilderPage />} />
                  <Route path="/tasks/:taskId" element={<TaskDetailPage />} />
                  <Route path="/tasks/:taskId/edit" element={<TaskBuilderPage />} />
                  <Route path="/runs" element={<RunsPage />} />
                  <Route path="/runs/:runId" element={<RunDetailPage />} />
                  <Route path="*" element={<Navigate to="/dashboard" replace />} />
                </Routes>
              </AppShell>
            }
          />
        </Routes>
      </ToastProvider>
    </BrowserRouter>
  );
}
