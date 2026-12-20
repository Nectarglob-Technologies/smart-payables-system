import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { Caption1, FluentProvider, MessageBar, MessageBarBody, Title1, webLightTheme } from "@fluentui/react-components";
import App from "./App";
import { startAuth, type AuthState } from "./auth";

const root = createRoot(document.getElementById("root")!);

function render(content: ReactNode) {
  root.render(
    <StrictMode>
      <FluentProvider theme={webLightTheme}>{content}</FluentProvider>
    </StrictMode>,
  );
}

function Waiting({ state }: { state: AuthState | null }) {
  return (
    <main style={{ padding: 48, display: "flex", flexDirection: "column", gap: 16 }}>
      <Title1>Smart Payables</Title1>
      {state?.error ? (
        <MessageBar intent="error">
          <MessageBarBody>{state.error}</MessageBarBody>
        </MessageBar>
      ) : (
        <Caption1>Signing you in with Microsoft…</Caption1>
      )}
    </main>
  );
}

// Sign-in first (outside React, so it runs once), then the app.
render(<Waiting state={null} />);
startAuth().then((state) => render(state.ready ? <App /> : <Waiting state={state} />));
