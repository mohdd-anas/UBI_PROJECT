import { useState } from "react";
import { post } from "../api";
import { ErrorBox } from "./ui";

export function Login({ onLoggedIn }: { onLoggedIn: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await post("/api/auth/login", { email, password });
      onLoggedIn();
    } catch {
      setError(new Error("Email or password is incorrect."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login panel stack">
      <div>
        <h1>Practice Desk</h1>
        <div className="muted">Sign in to your practice workspace.</div>
      </div>
      <form onSubmit={submit} className="stack">
        <label className="stack small">Email
          <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </label>
        <label className="stack small">Password
          <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </label>
        <ErrorBox error={error} />
        <button className="primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </div>
  );
}
