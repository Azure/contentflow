import {
  AuthenticationResult,
  BrowserCacheLocation,
  EventType,
  InteractionRequiredAuthError,
  PublicClientApplication,
} from "@azure/msal-browser";

import { isAuthConfigured, runtimeConfig } from "@/lib/runtimeConfig";

export const authEnabled = runtimeConfig.authEnabled;
export const apiScopes = runtimeConfig.apiScope ? [runtimeConfig.apiScope] : [];

/**
 * Microsoft Entra ID sign-in for the web app. Tokens are held only in MSAL's own cache
 * (sessionStorage, cleared when the tab closes) and attached to API calls as bearer tokens.
 */
export const msalInstance: PublicClientApplication | null =
  authEnabled && isAuthConfigured()
    ? new PublicClientApplication({
        auth: {
          clientId: runtimeConfig.clientId,
          authority: runtimeConfig.authority,
          redirectUri: window.location.origin,
          postLogoutRedirectUri: window.location.origin,
        },
        cache: { cacheLocation: BrowserCacheLocation.SessionStorage },
      })
    : null;

export async function initializeAuth(): Promise<void> {
  if (!msalInstance) return;
  await msalInstance.initialize();
  const result = await msalInstance.handleRedirectPromise();
  if (result?.account) {
    msalInstance.setActiveAccount(result.account);
  } else if (!msalInstance.getActiveAccount()) {
    const [account] = msalInstance.getAllAccounts();
    if (account) msalInstance.setActiveAccount(account);
  }
  msalInstance.addEventCallback((event) => {
    const payload = event.payload as AuthenticationResult | null;
    if (event.eventType === EventType.LOGIN_SUCCESS && payload?.account) {
      msalInstance.setActiveAccount(payload.account);
    }
  });
}

export async function signIn(): Promise<void> {
  await msalInstance?.loginRedirect({ scopes: apiScopes });
}

export async function signOut(): Promise<void> {
  const account = msalInstance?.getActiveAccount() ?? undefined;
  await msalInstance?.logoutRedirect({ account });
}

/** Access token for the ContentFlow API, or null when authentication is disabled. */
export async function getAccessToken(): Promise<string | null> {
  if (!authEnabled) return null;
  if (!msalInstance) throw new Error("Sign-in is not configured for this deployment");
  const account = msalInstance.getActiveAccount();
  if (!account) {
    await signIn();
    throw new Error("Sign-in required");
  }
  try {
    const result = await msalInstance.acquireTokenSilent({ scopes: apiScopes, account });
    return result.accessToken;
  } catch (error) {
    if (error instanceof InteractionRequiredAuthError) {
      await msalInstance.acquireTokenRedirect({ scopes: apiScopes, account });
      throw new Error("Sign-in required", { cause: error });
    }
    throw error;
  }
}
