import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MantineProvider, createTheme } from "@mantine/core";
import { Notifications } from "@mantine/notifications";
import "@mantine/core/styles.css";
import "@mantine/notifications/styles.css";
import "@aws-amplify/ui-react/styles.css";
import "./styles/theme.css";
import "./auth";
import { App } from "./App";

const theme = createTheme({
  primaryColor: "converge",
  primaryShade: { light: 6, dark: 4 },
  colors: {
    converge: [
      "#E8EEF6",
      "#D2DFEE",
      "#A6C0DD",
      "#79A0CC",
      "#4D80BB",
      "#2B629B",
      "#1F4E79",
      "#194065",
      "#13314F",
      "#0D2339",
    ],
  },
  fontFamily: 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif',
  defaultRadius: "md",
  respectReducedMotion: true,
});

const rootEl = document.getElementById("root");
if (!rootEl) {
  throw new Error("Root element #root not found");
}

createRoot(rootEl).render(
  <StrictMode>
    <MantineProvider theme={theme} defaultColorScheme="light">
      <Notifications position="top-right" />
      <App />
    </MantineProvider>
  </StrictMode>
);
