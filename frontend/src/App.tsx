import { useEffect, useState } from "react";

type Check = { ok: boolean; ms: number; error?: string; [k: string]: unknown };
type Deep = { ok: boolean; checks: Record<string, Check> };

// Phase 0 page: shows the environment diagnostics. Replaced by the real UI later.
export function App() {
  const [data, setData] = useState<Deep | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/health/deep")
      .then((r) => r.json())
      .then(setData)
      .catch((e) => setError(String(e)));
  }, []);

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", maxWidth: 760, margin: "2rem auto" }}>
      <h1>Practice Desk</h1>
      <p>Environment diagnostics (Phase 0)</p>
      {error && <p style={{ color: "crimson" }}>{error}</p>}
      {!data && !error && <p>Running checks…</p>}
      {data && (
        <table cellPadding={6} style={{ borderCollapse: "collapse", width: "100%" }}>
          <tbody>
            {Object.entries(data.checks).map(([name, c]) => (
              <tr key={name} style={{ borderTop: "1px solid #ddd" }}>
                <td>{c.ok ? "✅" : "❌"}</td>
                <td><strong>{name}</strong></td>
                <td>{c.ms} ms</td>
                <td><code style={{ fontSize: 12 }}>{c.error ?? JSON.stringify({ ...c, ok: undefined, ms: undefined })}</code></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}
