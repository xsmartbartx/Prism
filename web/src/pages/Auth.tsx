import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { get, post } from "../api";
import { useApp } from "../app-state";
import { NexoraFooter, ProductBar } from "../components/NexoraChrome";
import { ErrorBox, Logo, Spinner } from "../components/ui";

function AuthCard({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <>
      <ProductBar />
      <main id="main" className="center-page auth-page">
      <div className="card auth-card">
        <div className="card-pad stack">
          <div className="auth-logo"><Logo size={32} /> Prism</div>
          <div style={{ textAlign: "center" }}>
            <h1 style={{ fontSize: 20 }}>{title}</h1>
            {subtitle && <p className="muted" style={{ marginTop: 6 }}>{subtitle}</p>}
          </div>
          {children}
        </div>
      </div>
      </main>
      <NexoraFooter />
    </>
  );
}

function useSubmit() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

export function Setup() {
  const { refresh } = useApp();
  const nav = useNavigate();
  const [f, setF] = useState({ name: "", email: "", password: "", workspace_name: "" });
  const { busy, error, run } = useSubmit();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await post("/api/v1/setup", { ...f, workspace_name: f.workspace_name || "My workspace" });
      await refresh();
      nav("/datasets");
    });
  };
  return (
    <AuthCard title="Welcome to Prism" subtitle="Create the owner account for this instance.">
      <form className="stack" onSubmit={submit}>
        {error && <ErrorBox error={error} />}
        <label className="field">Your name<input className="input" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} autoComplete="name" /></label>
        <label className="field">Email<input className="input" type="email" required value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} autoComplete="email" /></label>
        <label className="field">
          Password <span className="hint">At least 10 characters.</span>
          <input className="input" type="password" required minLength={10} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} autoComplete="new-password" />
        </label>
        <label className="field">Workspace name<input className="input" placeholder="e.g. Finance team" value={f.workspace_name} onChange={(e) => setF({ ...f, workspace_name: e.target.value })} /></label>
        <button type="submit" className="btn btn-primary btn-block" disabled={busy}>{busy ? "Creating…" : "Create account"}</button>
      </form>
    </AuthCard>
  );
}

/** Whether this instance can email reset links (mail is set up): null while asking, and
 *  an error (with a retry) when it could not be asked — which is not the same as "no". */
const NEXORA_ACCOUNT = ((import.meta.env.VITE_NEXORA_ACCOUNT_URL as string | undefined) ?? "https://account.onenexora.com").replace(/\/+$/, "");

// What /api/v1/auth/nexora sends back on failure: a code, so a crafted link cannot put its own words here.
const NEXORA_ERRORS: Record<string, string> = {
  nexora_link_invalid: "That NEXORA sign-in link did not work. Try again.",
  nexora_no_account: "No Prism account uses the email of your NEXORA account. Ask a workspace admin to invite you.",
  nexora_other_account: "This Prism account is linked to a different NEXORA account. Sign in with your password.",
  nexora_off: "NEXORA sign-in is not available here. Sign in with your password.",
  nexora_busy: "Too many sign-in attempts. Try again in a few minutes.",
  account_deactivated: "This account is deactivated. Ask a workspace admin.",
};

function usePasswordReset() {
  const [on, setOn] = useState<boolean | null>(null);
  const [nexora, setNexora] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    get<{ password_reset?: boolean; nexora?: boolean }>("/api/v1/setup/status")
      .then((r) => { if (live) { setOn(!!r.password_reset); setNexora(!!r.nexora); } })
      .catch((e) => { if (live) setError(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [attempt]);
  return { on, nexora, error, retry: () => setAttempt((n) => n + 1) };
}

export function Login() {
  const { refresh } = useApp();
  const nav = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useSubmit();
  const reset = usePasswordReset();
  const [params] = useSearchParams();
  const failed = params.get("nexora_error");
  const nexoraError = failed ? (NEXORA_ERRORS[failed] ?? NEXORA_ERRORS.nexora_link_invalid) : null;
  return (
    <AuthCard title="Sign in" subtitle="Use the account your administrator created for you.">
      {reset.nexora && (
        <>
          <a className="btn btn-block" href={`${NEXORA_ACCOUNT}/sso/prism`}>Continue with NEXORA</a>
          <p className="muted small" style={{ textAlign: "center", margin: 0 }}>or with your Prism password</p>
        </>
      )}
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await post("/api/v1/auth/login", { email, password });
            await refresh();
            nav("/datasets");
          });
        }}
      >
        {(error ?? nexoraError) && <ErrorBox error={(error ?? nexoraError)!} />}
        <label className="field">Email<input className="input" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" autoFocus /></label>
        <label className="field">Password<input className="input" type="password" required value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" /></label>
        <button type="submit" className="btn btn-primary btn-block" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        {(reset.on === true || reset.error) && (
          <p className="small" style={{ textAlign: "center" }}><Link to={email ? `/forgot?email=${encodeURIComponent(email)}` : "/forgot"}>Forgot your password?</Link></p>
        )}
        {reset.on === false && <p className="muted small" style={{ textAlign: "center" }}>Forgot your password? Ask a workspace admin for a reset link.</p>}
      </form>
    </AuthCard>
  );
}

export function ForgotPassword() {
  const [params] = useSearchParams();
  const [email, setEmail] = useState(params.get("email") ?? "");
  const [sent, setSent] = useState<{ to: string; hours: number } | null>(null);
  const { busy, error, run } = useSubmit();
  const reset = usePasswordReset();
  if (reset.error && reset.on === null)
    return (
      <AuthCard title="Reset your password">
        <ErrorBox error={`Could not reach Prism: ${reset.error}`} />
        <button className="btn btn-primary btn-block" onClick={reset.retry}>Try again</button>
        <Link to="/login" className="btn btn-block">Back to sign in</Link>
      </AuthCard>
    );
  if (reset.on === null) return <div className="center-page"><Spinner /></div>;
  if (!reset.on)
    return (
      <AuthCard title="Reset your password" subtitle="This Prism can't email reset links.">
        <p className="muted small" style={{ textAlign: "center" }}>Ask a workspace admin for a reset link.</p>
        <Link to="/login" className="btn btn-block">Back to sign in</Link>
      </AuthCard>
    );
  if (sent)
    return (
      <AuthCard title="Check your email">
        <p className="muted" style={{ textAlign: "center" }}>
          If <strong>{sent.to}</strong> is the address of a Prism account here, a link to choose a new password is on its way.
          It works once, for {sent.hours === 1 ? "an hour" : `${sent.hours} hours`}.
        </p>
        <p className="muted small" style={{ textAlign: "center" }}>Nothing after a few minutes? Check your spam folder, or ask a workspace admin for a reset link.</p>
        <Link to="/login" className="btn btn-block">Back to sign in</Link>
      </AuthCard>
    );
  return (
    <AuthCard title="Reset your password" subtitle="Enter your account's email address and we'll send you a link to choose a new password.">
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const r = await post<{ expires_in_hours: number }>("/api/v1/auth/forgot", { email });
            setSent({ to: email.trim(), hours: r.expires_in_hours });
          });
        }}
      >
        {error && <ErrorBox error={error} />}
        <label className="field">Email<input className="input" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" autoFocus /></label>
        <button type="submit" className="btn btn-primary btn-block" disabled={busy}>{busy ? "Sending…" : "Email me a link"}</button>
        <p className="small" style={{ textAlign: "center" }}><Link to="/login">Back to sign in</Link></p>
      </form>
    </AuthCard>
  );
}

interface InviteInfo { email: string; role: string; kind: string; workspace: string }

export function AcceptInvite() {
  const { token = "" } = useParams();
  const { refresh } = useApp();
  const nav = useNavigate();
  const [info, setInfo] = useState<InviteInfo | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useSubmit();

  useEffect(() => {
    get<InviteInfo>(`/api/v1/invites/${encodeURIComponent(token)}`).then(setInfo).catch((e) => setLoadErr(e.message));
  }, [token]);

  if (loadErr)
    return (
      <AuthCard title="Link unavailable">
        <ErrorBox error={loadErr} />
        <Link to="/login" className="btn btn-block">Go to sign in</Link>
      </AuthCard>
    );
  if (!info) return <div className="center-page"><Spinner /></div>;
  const reset = info.kind === "reset" || info.kind === "self_reset";
  return (
    <AuthCard
      title={reset ? "Choose a new password" : `Join ${info.workspace}`}
      subtitle={reset ? info.email : `You've been invited as ${info.role} (${info.email}).`}
    >
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await post(`/api/v1/invites/${encodeURIComponent(token)}/accept`, { name, password });
            await refresh();
            nav("/datasets");
          });
        }}
      >
        {error && <ErrorBox error={error} />}
        {!reset && <label className="field">Your name<input className="input" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" /></label>}
        <label className="field">
          {reset ? "New password" : "Choose a password"} <span className="hint">At least 10 characters.</span>
          <input className="input" type="password" required minLength={10} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
        </label>
        <button type="submit" className="btn btn-primary btn-block" disabled={busy}>{reset ? "Save password" : "Join workspace"}</button>
      </form>
    </AuthCard>
  );
}
