// Links in notification emails: /?invoice=<id> opens that invoice, /?tab=exceptions a tab.
// Kept through the Microsoft sign-in page (it comes back to the start page), and read once.
const KEY = "sp-deeplink";

export function rememberDeepLink(): void {
  try {
    if (window.location.search) sessionStorage.setItem(KEY, window.location.search);
  } catch {
    /* private mode: the link just opens the start page */
  }
}

let cached: URLSearchParams | null = null;

export function deepLink(): URLSearchParams {
  if (cached) return cached;
  let search = window.location.search;
  try {
    search = search || sessionStorage.getItem(KEY) || "";
    sessionStorage.removeItem(KEY);
  } catch {
    /* ignore */
  }
  cached = new URLSearchParams(search);
  if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
  return cached;
}

// Read without removing (React may run an initialiser twice); forget it once it's been used.
export function takeDeepLink(name: string): string | null {
  return deepLink().get(name);
}

export function forgetDeepLink(name: string): void {
  deepLink().delete(name);
}
