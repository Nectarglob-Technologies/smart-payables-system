// Sign-in. The backend says which mode (GET /api/v1/auth/config, AUTH_MODE in backend\.env):
// - "entra": Microsoft Entra ID with MSAL. Not signed in -> Microsoft's sign-in page (instant
//   if already signed in to Microsoft 365 in this browser). Every API call then carries an
//   access token for our API; MSAL renews it quietly in the background.
// - "local": the "Signed in as" demo-user dropdown (development and tests only).
import {
  InteractionRequiredAuthError,
  PublicClientApplication,
  type AccountInfo,
} from "@azure/msal-browser";
import { setTokenProvider } from "./api";
import { rememberDeepLink } from "./deepLink";

interface AuthConfig {
  mode: "local" | "entra";
  tenant_id?: string;
  client_id?: string;
  authority?: string;
  scope?: string;
  configured?: boolean;
}

export interface AuthState {
  mode: "local" | "entra";
  ready: boolean; // false while we're being sent to Microsoft's sign-in page
  error?: string;
}

let msal: PublicClientApplication | null = null;
let account: AccountInfo | null = null;
let scopes: string[] = [];
export let authMode: "local" | "entra" = "local";

export async function startAuth(): Promise<AuthState> {
  let config: AuthConfig;
  try {
    const response = await fetch("/api/v1/auth/config");
    config = (await response.json()) as AuthConfig;
  } catch {
    return { mode: "local", ready: false, error: "API not reachable: is scripts\\run_api.ps1 running?" };
  }
  authMode = config.mode;
  if (config.mode !== "entra") return { mode: "local", ready: true };
  if (!config.configured || !config.client_id || !config.authority || !config.scope) {
    return {
      mode: "entra",
      ready: false,
      error:
        "Sign-in is switched on (AUTH_MODE=entra) but not set up: fill in ENTRA_TENANT_ID, " +
        "ENTRA_API_CLIENT_ID, ENTRA_API_URI and ENTRA_WEB_CLIENT_ID in backend\\.env and restart the API.",
    };
  }
  scopes = [config.scope];
  msal = new PublicClientApplication({
    auth: {
      clientId: config.client_id,
      authority: config.authority,
      redirectUri: window.location.origin,
      postLogoutRedirectUri: window.location.origin,
    },
    cache: { cacheLocation: "localStorage" }, // stay signed in across tabs and restarts
  });
  try {
    await msal.initialize();
    const result = await msal.handleRedirectPromise(); // back from Microsoft's page?
    account = result?.account ?? msal.getActiveAccount() ?? msal.getAllAccounts()[0] ?? null;
    if (!account) {
      rememberDeepLink(); // a link from a notification email survives the sign-in page
      await msal.loginRedirect({ scopes });
      return { mode: "entra", ready: false };
    }
    msal.setActiveAccount(account);
  } catch (e) {
    return { mode: "entra", ready: false, error: `Sign-in failed: ${(e as Error).message}` };
  }
  setTokenProvider(accessToken);
  return { mode: "entra", ready: true };
}

async function accessToken(): Promise<string | null> {
  if (!msal || !account) return null;
  try {
    const result = await msal.acquireTokenSilent({ scopes, account });
    return result.accessToken;
  } catch (e) {
    if (e instanceof InteractionRequiredAuthError) {
      await msal.acquireTokenRedirect({ scopes, account }); // e.g. the session ran out
    }
    throw e;
  }
}

export function signedInName(): string {
  return account?.name ?? account?.username ?? "";
}

export function signOut(): void {
  if (msal) void msal.logoutRedirect({ account });
}
