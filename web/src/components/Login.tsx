import { useEffect, useState } from "react";
import { api, type AuthStatus } from "../api";

export function Login({
  status: initialStatus,
  onSuccess,
}: {
  status?: AuthStatus | null;
  onSuccess: () => void;
}) {
  const [status, setStatus] = useState<AuthStatus | null>(initialStatus ?? null);
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(() => {
    try {
      return new URLSearchParams(window.location.search).get("sso_error");
    } catch {
      return null;
    }
  });
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (initialStatus) {
      setStatus(initialStatus);
      return;
    }
    api
      .authStatus()
      .then((s) => setStatus(s))
      .catch(() => {});
  }, [initialStatus]);

  const needsSetup = Boolean(status?.needsSetup);
  const sso = status?.sso;
  const ssoOnly = Boolean(sso?.enabled && sso?.only && !needsSetup);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (needsSetup) {
      if (password.length < 8) {
        setError("Password must be at least 8 characters.");
        return;
      }
      if (password !== repeat) {
        setError("Passwords do not match.");
        return;
      }
    }
    setBusy(true);
    try {
      if (needsSetup) {
        await api.setupPassword(password);
      } else {
        await api.login(password);
      }
      onSuccess();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex h-[100dvh] items-center justify-center px-4">
      <form onSubmit={submit} className="w-full max-w-[19rem]">
        <div className="mb-6 flex flex-col items-center text-center">
          <img
            src="/logo-512.png"
            alt=""
            className="h-16 w-16 object-contain"
            draggable={false}
          />
          <h1 className="mt-3 text-base font-semibold tracking-tight text-fg">Pythagoras</h1>
          <p className="mt-1 text-xs text-fg-subtle">
            {needsSetup
              ? "Choose an admin password to protect this portal."
              : "Give it a task, close the browser, come back later."}
          </p>
        </div>

        {sso?.enabled && !needsSetup && (
          <a
            href="/api/auth/oidc/start"
            className="mb-3 flex w-full items-center justify-center rounded-xl bg-accent px-3 py-2.5 text-sm font-medium text-accent-fg transition hover:opacity-90"
          >
            Sign in with {sso.name || "SSO"}
          </a>
        )}

        {!ssoOnly && (
          <>
            {sso?.enabled && !needsSetup && (
              <div className="my-3 flex items-center gap-2 text-[11px] text-fg-faint">
                <span className="h-px flex-1 bg-line" />
                <span>or password</span>
                <span className="h-px flex-1 bg-line" />
              </div>
            )}

            <input
              autoFocus
              type="password"
              autoComplete={needsSetup ? "new-password" : "current-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={needsSetup ? "New password (8+ chars)" : "Password"}
              className="w-full rounded-xl border border-line bg-surface px-3.5 py-2.5 text-sm text-fg outline-none transition placeholder:text-fg-faint focus:border-accent/50 focus:ring-4 focus:ring-accent/10"
            />

            {needsSetup && (
              <input
                type="password"
                autoComplete="new-password"
                value={repeat}
                onChange={(e) => setRepeat(e.target.value)}
                placeholder="Repeat password"
                className="mt-2 w-full rounded-xl border border-line bg-surface px-3.5 py-2.5 text-sm text-fg outline-none transition placeholder:text-fg-faint focus:border-accent/50 focus:ring-4 focus:ring-accent/10"
              />
            )}

            <button
              type="submit"
              disabled={busy || !password || (needsSetup && !repeat)}
              className={`mt-3 w-full rounded-xl px-3 py-2.5 text-sm font-medium transition hover:opacity-90 disabled:opacity-40 ${
                sso?.enabled && !needsSetup
                  ? "border border-line bg-surface text-fg hover:bg-raised"
                  : "bg-accent text-accent-fg"
              }`}
            >
              {busy
                ? needsSetup
                  ? "Saving…"
                  : "Checking…"
                : needsSetup
                  ? "Set password & sign in"
                  : "Sign in"}
            </button>
          </>
        )}

        {error && <p className="mt-2.5 text-xs text-danger">{error}</p>}
      </form>
    </div>
  );
}
