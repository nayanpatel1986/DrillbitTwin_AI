import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { ThemeProvider, createTheme } from "@mui/material";
import ViewerTwin from "../src/pages/ViewerTwin";
import DrillingTwin from "../src/pages/DrillingTwin";
import EnergyDashboard from "../src/pages/EnergyDashboard";
import GenSetHub from "../src/pages/GenSetHub";
import Assets from "../src/pages/Assets";
import DrillingOverview from "../src/components/Analytics/DrillingOverview";
import DrillingPerformance from "../src/components/Analytics/DrillingPerformance";
import WellboreIntelligence from "../src/components/Analytics/WellboreIntelligence";
import DrillstringOperations from "../src/components/Analytics/DrillstringOperations";
import PredictiveIntelligence from "../src/components/Analytics/PredictiveIntelligence";
import RigPerformance from "../src/components/Analytics/RigPerformance";
import AnalyticsReports from "../src/components/Analytics/AnalyticsReports";
import AnalyticsHealth from "../src/components/Analytics/AnalyticsHealth";
import OperationsTime from "../src/components/Analytics/OperationsTime";
import HydraulicsMud from "../src/components/Analytics/HydraulicsMud";

global.localStorage = {
  getItem: (key) => (key === "user_role" ? "viewer" : null),
  setItem() {},
  removeItem() {},
};
global.window = {
  innerWidth: 1920,
  innerHeight: 1080,
  location: { pathname: "/viewer-twin" },
  addEventListener() {},
  removeEventListener() {},
  matchMedia: () => ({ matches: false, addListener() {}, removeListener() {} }),
};
const theme = createTheme({ palette: { mode: "dark" } });
let failures = 0;
const warn = console.error;
console.error = (...args) => {
  if (!String(args[0]).startsWith("Warning: useLayoutEffect")) warn(...args);
};
for (const [name, Component] of Object.entries({
  ViewerTwin,
  DrillingTwin,
  EnergyDashboard,
  GenSetHub,
  Assets,
  DrillingOverview,
  DrillingPerformance,
  WellboreIntelligence,
  DrillstringOperations,
  RigPerformance,
  PredictiveIntelligence,
  AnalyticsReports,
  AnalyticsHealth,
  OperationsTime,
  HydraulicsMud,
})) {
  try {
    const html = renderToString(
      <MemoryRouter>
        <ThemeProvider theme={theme}>
          <Component />
        </ThemeProvider>
      </MemoryRouter>,
    );
    if (!html.length || html.includes(">NaN<"))
      throw new Error("Invalid empty-state output");
    console.log(`PASS empty-state render: ${name}`);
  } catch (error) {
    failures++;
    console.log(`FAIL empty-state render: ${name}: ${error.stack}`);
  }
}
process.exitCode = failures ? 1 : 0;
