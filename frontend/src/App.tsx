import { BrowserRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import AnalysisPage from "./pages/AnalysisPage";
import ResearchPage from "./pages/ResearchPage";
import OptionsPage from "./pages/OptionsPage";
import OptionsSimPage from "./pages/OptionsSimPage";
import DashboardPage from "./pages/DashboardPage";
import FullChartPage from "./pages/FullChartPage";
import PortfolioView from "./components/PortfolioView";
import ScreenerPage from "./pages/ScreenerPage";
import "./App.css";

// Page shell. Navigation is real routing rather than the `activeView`
// ternary this replaced, so pages are linkable and the back button works --
// which matters most inside the dashboard, where each tab is its own URL.
export default function App() {
  return (
    <BrowserRouter>
      <div className="app-root">
        <nav className="tab-bar">
          <h1>market_lab</h1>
          <NavLink to="/dashboard" className={({ isActive }) => (isActive ? "tab active" : "tab")}>
            Dashboard
          </NavLink>
          <NavLink to="/screener" className={({ isActive }) => (isActive ? "tab active" : "tab")}>
            Screener
          </NavLink>
          <NavLink to="/portfolio" className={({ isActive }) => (isActive ? "tab active" : "tab")}>
            Portfolio
          </NavLink>
          <NavLink to="/options" className={({ isActive }) => (isActive ? "tab active" : "tab")}>
            Options
          </NavLink>
          <NavLink to="/research" className={({ isActive }) => (isActive ? "tab active" : "tab")}>
            Research
          </NavLink>
          <NavLink to="/analysis" className={({ isActive }) => (isActive ? "tab active" : "tab")}>
            Analysis
          </NavLink>
        </nav>

        <Routes>
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/dashboard/:tabId" element={<DashboardPage />} />
          <Route path="/screener" element={<ScreenerPage />} />
          <Route path="/portfolio" element={<PortfolioView />} />
          <Route path="/options" element={<OptionsPage />} />
          {/* Linked from the Options page rather than a sixth nav tab. */}
          <Route path="/options/sim" element={<OptionsSimPage />} />
          <Route path="/research" element={<ResearchPage />} />
          <Route path="/analysis" element={<AnalysisPage />} />
          {/* Full-size single chart, opened in its own browser tab from a card. */}
          <Route path="/chart/:cardId" element={<FullChartPage />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Routes>
      </div>
    </BrowserRouter>
  );
}
