import { useEffect, useState } from "react";
import {
  LuCheck,
  LuChevronDown,
  LuChevronRight,
  LuLogOut,
  LuRefreshCw,
  LuShieldAlert,
} from "react-icons/lu";
import { api, type AuthStatus, type SsoInput, type SsoState } from "../api";
import { ConfirmDialog } from "./Modal";

const inputCls =
  "w-full rounded-lg border border-line bg-raised/60 px-3 py-2 text-sm text-fg outline-none transition placeholder:text-fg-faint focus:border-accent/60";
const primaryCls =
  "inline-flex items-center gap-1.5 rounded-lg bg-accent/15 px-3 py-1.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/30 transition hover:bg-accent/25 disabled:opacity-40";
const btnCls =
  "inline-flex items-center gap-1.5 rounded-lg border border-line bg-raised/60 px-3 py-1.5 text-xs text-fg-muted transition hover:border-accent/40 hover:text-fg disabled:opacity-40";

export function AuthPanel({ onError }: { onError: (msg: string) => void }) {
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [sso, setSso] = useState<SsoState | null>(null);
  const [loading, setLoading] = useState(true);

  // Password change form
  const [currentPw, setCurrentPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [repeatPw, setRepeatPw] = useState("");
  const [pwBusy, setPwBusy] = useState(false);
  const [pwSaved, setPwSaved] = useState(false);

  // SSO form
  const [ssoOpen, setSsoOpen] = useState(false);
  const [issuer, setIssuer] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [removeSecret, setRemoveSecret] = useState(false);
  const [redirectUrl, setRedirectUrl] = useState("");
  const [scopes, setScopes] = useState("openid profile email");
  const [name, setName] = useState("");
  const [endSession, setEndSession] = useState(false);
  const [only, setOnly] = useState(false);
  const [ssoPassword, setSsoPassword] = useState("");
  const [ssoBusy, setSsoBusy] = useState(false);
  const [ssoSaved, setSsoSaved] = useState<string | null>(null);
  const [confirmDisableSso, setConfirmDisableSso] = useState(false);

  const hydrateSso = (next: SsoState) => {
    setSso(next);
    const s = next.settings;
    setIssuer(s?.issuer ?? "");
    setClientId(s?.clientId ?? "");
    setClientSecret("");
    setRemoveSecret(false);
    setRedirectUrl(s?.redirectUrl ?? `${window.location.origin}${next.callbackPath}`);
    setScopes(s?.scopes ?? "openid profile email");
    setName(s?.name ?? "");
    setEndSession(Boolean(s?.endSession));
    setOnly(Boolean(next.only));
    if (next.enabled) setSsoOpen(true);
  };

  const load = async () => {
    try {
      const [st, ssoState] = await Promise.all([api.authStatus(), api.sso()]);
      setStatus(st);
      hydrateSso(ssoState);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  if (loading || !status) {
    return (
      <p className="flex items-center gap-2 py-6 text-sm text-fg-subtle">
        <LuRefreshCw className="h-3.5 w-3.5 animate-spin" /> Loading authentication settings…
      </p>
    );
  }

  if (!status.authRequired) {
    return (
      <div className="rounded-xl border border-dashed border-line px-4 py-6 text-center text-sm text-fg-muted">
        <p>Authentication is disabled because <code className="font-mono">PORTAL_ALLOW_NO_PASSWORD</code> is set.</p>
        <p className="mt-1 text-xs text-fg-faint">
          The server binds to <code className="font-mono">127.0.0.1</code> only unless{" "}
          <code className="font-mono">ALLOW_OPEN=1</code> is set.
        </p>
      </div>
    );
  }

  const submitPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwSaved(false);
    if (newPw.length < 8) {
      onError("New password must be at least 8 characters.");
      return;
    }
    if (newPw !== repeatPw) {
      onError("The two new password entries do not match.");
      return;
    }
    setPwBusy(true);
    try {
      await api.changePassword(currentPw, newPw);
      setCurrentPw("");
      setNewPw("");
      setRepeatPw("");
      setPwSaved(true);
      await load();
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setPwBusy(false);
    }
  };

  const signOut = async () => {
    try {
      const res = await api.logout();
      if (res.endSessionUrl) {
        window.location.href = res.endSessionUrl;
      } else {
        window.location.reload();
      }
    } catch (err) {
      onError((err as Error).message);
    }
  };

  const saveSso = async (e: React.FormEvent) => {
    e.preventDefault();
    setSsoBusy(true);
    setSsoSaved(null);
    const settings: SsoInput = {
      issuer,
      clientId,
      ...(clientSecret ? { clientSecret } : removeSecret ? { clientSecret: null } : {}),
      redirectUrl,
      scopes,
      name,
      endSession,
    };
    try {
      const next = await api.saveSso({
        currentPassword: ssoPassword,
        settings,
        only,
      });
      hydrateSso(next);
      setSsoPassword("");
      setSsoSaved("Single sign-on saved and discovery verified.");
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSsoBusy(false);
    }
  };

  const disableSso = async () => {
    setConfirmDisableSso(false);
    setSsoBusy(true);
    setSsoSaved(null);
    try {
      const next = await api.deleteSso(ssoPassword);
      hydrateSso(next);
      setSsoPassword("");
      setSsoSaved("Single sign-on disabled.");
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSsoBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <section>
        <div className="mb-3 flex items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-medium text-fg">Password</h3>
            <p className="mt-0.5 text-xs text-fg-faint">
              Stored hashed with <code className="font-mono">scrypt</code> in SQLite. Changing it
              signs out every other browser while keeping this one signed in.
            </p>
          </div>
          <button type="button" onClick={() => void signOut()} className={btnCls}>
            <LuLogOut className="h-3.5 w-3.5" /> Sign out
          </button>
        </div>

        {status.passwordShort && (
          <div className="mb-3 flex items-start gap-2 rounded-xl border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
            <LuShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              Your migrated password is shorter than 8 characters. Choose a longer password below.
            </span>
          </div>
        )}

        <form
          onSubmit={submitPassword}
          className="max-w-sm space-y-3 rounded-xl border border-line bg-raised/40 p-3.5"
        >
          <label className="block">
            <span className="text-xs text-fg-muted">Current password</span>
            <input
              type="password"
              autoComplete="current-password"
              value={currentPw}
              onChange={(e) => setCurrentPw(e.target.value)}
              className={`${inputCls} mt-1`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">New password (min 8 characters)</span>
            <input
              type="password"
              autoComplete="new-password"
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              className={`${inputCls} mt-1`}
            />
          </label>
          <label className="block">
            <span className="text-xs text-fg-muted">Repeat new password</span>
            <input
              type="password"
              autoComplete="new-password"
              value={repeatPw}
              onChange={(e) => setRepeatPw(e.target.value)}
              className={`${inputCls} mt-1`}
            />
          </label>
          {pwSaved && (
            <p role="status" className="flex items-center gap-1 text-xs text-ok">
              <LuCheck className="h-3.5 w-3.5" /> Password changed.
            </p>
          )}
          <button
            type="submit"
            disabled={pwBusy || !currentPw || !newPw || !repeatPw}
            className={primaryCls}
          >
            {pwBusy ? "Saving…" : "Change password"}
          </button>
        </form>
      </section>

      {sso && (
        <section className="overflow-hidden rounded-xl border border-line bg-raised/30">
          <button
            type="button"
            onClick={() => setSsoOpen((v) => !v)}
            className="flex w-full items-center gap-2 px-3.5 py-3 text-left transition hover:bg-fg/5"
          >
            {ssoOpen ? (
              <LuChevronDown className="h-4 w-4 text-fg-faint" />
            ) : (
              <LuChevronRight className="h-4 w-4 text-fg-faint" />
            )}
            <div className="min-w-0 flex-1">
              <span className="text-sm font-medium text-fg">Single Sign-On (OIDC)</span>
              <span className="ml-2 text-xs text-fg-faint">
                {sso.enabled ? (sso.only ? "SSO only" : "Enabled alongside password") : "Off"}
              </span>
            </div>
          </button>

          {ssoOpen && (
            <form onSubmit={saveSso} className="space-y-3 border-t border-line p-3.5">
              <p className="text-xs text-fg-faint">
                Connect Authentik, Authelia, Pocket ID, Keycloak, Google, or any OpenID Connect
                provider. Discovery is verified before saving so bad settings cannot lock you out.
              </p>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block sm:col-span-2">
                  <span className="text-xs text-fg-muted">Issuer URL</span>
                  <input
                    value={issuer}
                    onChange={(e) => setIssuer(e.target.value)}
                    placeholder="https://auth.example.com/application/o/pythagoras/"
                    className={`${inputCls} mt-1 font-mono text-xs`}
                  />
                </label>
                <label className="block">
                  <span className="text-xs text-fg-muted">Client ID</span>
                  <input
                    value={clientId}
                    onChange={(e) => setClientId(e.target.value)}
                    className={`${inputCls} mt-1 font-mono text-xs`}
                  />
                </label>
                <label className="block">
                  <span className="text-xs text-fg-muted">
                    Client secret {sso.settings?.hasSecret ? "(stored — leave blank to keep)" : "(optional for PKCE)"}
                  </span>
                  <input
                    type="password"
                    value={clientSecret}
                    onChange={(e) => {
                      setClientSecret(e.target.value);
                      if (e.target.value) setRemoveSecret(false);
                    }}
                    placeholder={sso.settings?.hasSecret ? "••••••••" : "Optional"}
                    className={`${inputCls} mt-1 font-mono text-xs`}
                  />
                </label>
                <label className="block sm:col-span-2">
                  <span className="text-xs text-fg-muted">
                    Redirect URL (register this at your provider)
                  </span>
                  <input
                    value={redirectUrl}
                    onChange={(e) => setRedirectUrl(e.target.value)}
                    className={`${inputCls} mt-1 font-mono text-xs`}
                  />
                </label>
                <label className="block">
                  <span className="text-xs text-fg-muted">Scopes</span>
                  <input
                    value={scopes}
                    onChange={(e) => setScopes(e.target.value)}
                    className={`${inputCls} mt-1 font-mono text-xs`}
                  />
                </label>
                <label className="block">
                  <span className="text-xs text-fg-muted">Login button label</span>
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="e.g. Authentik"
                    className={`${inputCls} mt-1`}
                  />
                </label>
              </div>

              {sso.settings?.hasSecret && !clientSecret && (
                <label className="flex items-center gap-2 text-xs text-fg-muted">
                  <input
                    type="checkbox"
                    className="accent-accent"
                    checked={removeSecret}
                    onChange={(e) => setRemoveSecret(e.target.checked)}
                  />
                  Remove stored client secret (use public PKCE client)
                </label>
              )}

              <label className="flex items-center gap-2 text-xs text-fg-muted">
                <input
                  type="checkbox"
                  className="accent-accent"
                  checked={endSession}
                  onChange={(e) => setEndSession(e.target.checked)}
                />
                Sign out at provider&apos;s end_session_endpoint on logout
              </label>

              <label className="flex items-center gap-2 text-xs text-fg-muted">
                <input
                  type="checkbox"
                  className="accent-accent"
                  checked={only}
                  onChange={(e) => setOnly(e.target.checked)}
                />
                SSO-only mode (hide password login form and reject password logins)
              </label>

              <label className="block max-w-sm">
                <span className="text-xs text-fg-muted">Current password (required to change SSO)</span>
                <input
                  type="password"
                  autoComplete="current-password"
                  value={ssoPassword}
                  onChange={(e) => setSsoPassword(e.target.value)}
                  className={`${inputCls} mt-1`}
                />
              </label>

              {ssoSaved && (
                <p role="status" className="text-xs text-ok">
                  {ssoSaved}
                </p>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  disabled={ssoBusy || !issuer.trim() || !clientId.trim() || !ssoPassword}
                  className={primaryCls}
                >
                  {ssoBusy ? "Verifying…" : "Verify & save SSO"}
                </button>
                {sso.enabled && (
                  <button
                    type="button"
                    disabled={ssoBusy || !ssoPassword}
                    onClick={() => setConfirmDisableSso(true)}
                    className="rounded-lg border border-danger/35 px-3 py-1.5 text-xs text-danger hover:bg-danger/10 disabled:opacity-40"
                  >
                    Disable SSO
                  </button>
                )}
              </div>
            </form>
          )}
        </section>
      )}

      {confirmDisableSso && (
        <ConfirmDialog
          title="Disable Single Sign-On?"
          message="Users will sign in with the portal password again."
          confirmLabel="Disable SSO"
          onCancel={() => setConfirmDisableSso(false)}
          onConfirm={() => void disableSso()}
        />
      )}
    </div>
  );
}
