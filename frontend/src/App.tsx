import { useCallback, useEffect, useState } from "react";
import { api, post, setUnauthorizedHandler } from "./api";
import { Login } from "./components/Login";
import { Workspace } from "./components/Workspace";
import { ErrorBox, Spinner } from "./components/ui";
import type { Client, Me } from "./types";

// The selected firm/client live in the URL hash (#/firm/<id>/client/<id>) so a reload keeps
// the context. They are only a UI hint: every API call is re-authorized by the server.
function readHash(): { firm?: string; client?: string } {
  const m = window.location.hash.match(/^#\/firm\/([\w-]+)(?:\/client\/([\w-]+))?/);
  return m ? { firm: m[1], client: m[2] } : {};
}

export function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined); // undefined = checking session
  const [firmId, setFirmId] = useState<string | null>(null);
  const [clients, setClients] = useState<Client[] | null>(null);
  const [clientId, setClientId] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  const loadMe = useCallback(() => {
    api<Me>("/api/auth/me").then(setMe).catch(() => setMe(null));
  }, []);
  useEffect(() => {
    setUnauthorizedHandler(() => setMe(null));
    loadMe();
  }, [loadMe]);

  // pick the firm: from the URL if it is one of mine, else the first membership
  useEffect(() => {
    if (!me) return;
    const wanted = readHash().firm;
    setFirmId(me.firms.find((f) => f.id === wanted)?.id ?? me.firms[0]?.id ?? null);
  }, [me]);

  useEffect(() => {
    if (!firmId) return;
    setClients(null);
    api<{ clients: Client[] }>(`/api/firms/${firmId}/clients`)
      .then((r) => {
        setClients(r.clients);
        const wanted = readHash().client;
        setClientId(r.clients.find((c) => c.id === wanted)?.id ?? r.clients[0]?.id ?? null);
      })
      .catch(setError);
  }, [firmId]);

  useEffect(() => {
    if (firmId) window.location.hash = `#/firm/${firmId}${clientId ? `/client/${clientId}` : ""}`;
  }, [firmId, clientId]);

  async function logout() {
    await post("/api/auth/logout").catch(() => undefined);
    setMe(null);
    setFirmId(null);
    setClients(null);
    setClientId(null);
    window.location.hash = "";
  }

  if (me === undefined) return <div className="page"><Spinner /></div>;
  if (me === null) return <Login onLoggedIn={loadMe} />;

  const firm = me.firms.find((f) => f.id === firmId);
  const client = clients?.find((c) => c.id === clientId);
  return (
    <>
      <header className="topbar">
        <span className="brand">Practice Desk</span>
        {me.firms.length > 1 ? (
          <select value={firmId ?? ""} onChange={(e) => { setClientId(null); setFirmId(e.target.value); }} aria-label="Firm">
            {me.firms.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
          </select>
        ) : null}
        <span className="context-pill" data-testid="active-context">
          Firm <strong>{firm?.name ?? "—"}</strong> ({firm?.role.replace("_", " ")}) · Client <strong>{client?.name ?? "none selected"}</strong>
        </span>
        {clients && clients.length > 0 && (
          <select value={clientId ?? ""} onChange={(e) => setClientId(e.target.value)} aria-label="Client" data-testid="client-switcher">
            {clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        )}
        <span className="grow" />
        <span className="small">{me.user.display_name} · {me.user.email}</span>
        <button onClick={logout}>Sign out</button>
      </header>
      <ErrorBox error={error} />
      {me.firms.length === 0 && <div className="page"><div className="alert warn">You are not a member of any firm.</div></div>}
      {clients && clients.length === 0 && (
        <div className="page"><div className="alert info">You have no client workspaces assigned in this firm.</div></div>
      )}
      {clientId && <Workspace key={clientId} clientId={clientId} />}
    </>
  );
}
