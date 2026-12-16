import { useState } from "react";
import { clientBase, post } from "../api";
import type { Citation, DocumentSummary, EvidenceTarget, QueryResult } from "../types";
import { ErrorBox } from "./ui";

const STATUS_BADGE: Record<QueryResult["status"], [string, string]> = {
  answered: ["b-ok", "Answered"], not_found: ["b-muted", "Not found"], conflict: ["b-warn", "Conflicting evidence"],
};
const CACHE_BADGE: Record<QueryResult["cache"]["status"], string> = { HIT: "b-ok", MISS: "b-info", BYPASS: "b-warn" };

export function Ask({ clientId, documents, onOpenEvidence }: {
  clientId: string; documents: DocumentSummary[]; onOpenEvidence: (t: EvidenceTarget) => void;
}) {
  const ready = documents.filter((d) => d.status === "READY");
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState("");
  const [noCache, setNoCache] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [error, setError] = useState<unknown>(null);

  async function ask(e: React.FormEvent) {
    e.preventDefault();
    if (question.trim().length < 3) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await post<QueryResult>(`${clientBase(clientId)}/query`, {
        question, document_id: scope || null, no_cache: noCache,
      }));
    } catch (err) {
      setError(err);
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  const open = (c: Citation) => onOpenEvidence({
    documentId: c.document_id, filename: c.filename, pageNo: c.page_no, bbox: c.bbox, lineIds: c.line_ids,
    title: `Citation [${c.n}]`, quote: c.quote, section: c.section,
  });
  const byN = new Map(result?.citations.map((c) => [c.n, c]) ?? []);

  return (
    <div className="panel stack">
      <h2>Ask</h2>
      <form onSubmit={ask} className="stack">
        <textarea rows={2} value={question} onChange={(e) => setQuestion(e.target.value)} aria-label="Question"
          placeholder="e.g. Who supplied our steel, and what GSTIN is listed for the supplier?"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); (e.currentTarget.form as HTMLFormElement).requestSubmit(); } }} />
        <div className="row wrap">
          <select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Search scope" style={{ maxWidth: 380 }}>
            <option value="">All READY documents in this client ({ready.length})</option>
            {ready.map((d) => <option key={d.document_id} value={d.document_id}>Only: {d.filename}</option>)}
          </select>
          <label className="row small"><input type="checkbox" checked={noCache} onChange={(e) => setNoCache(e.target.checked)} /> bypass cache</label>
          <span className="grow" />
          <button className="primary" disabled={busy || question.trim().length < 3}>{busy ? "Searching…" : "Ask"}</button>
        </div>
        {ready.length === 0 && <div className="small muted">No READY documents yet — only READY documents are searched.</div>}
      </form>
      <ErrorBox error={error} />
      {result && (
        <div className="stack" data-testid="answer">
          <div className="row wrap">
            <span className={`badge ${STATUS_BADGE[result.status][0]}`} data-testid="answer-status">{STATUS_BADGE[result.status][1]}</span>
            <span className={`badge ${CACHE_BADGE[result.cache.status]}`} data-testid="cache-status"
              title={result.cache.reason ?? (result.cache.cached_at ? `cached at ${result.cache.cached_at}` : "")}>
              cache {result.cache.status}
            </span>
            <span className="small muted">
              {result.cache.status === "HIT"
                ? `${result.timings_ms.total} ms (first answer took ${result.timings_ms.original?.total ?? "?"} ms)`
                : `retrieval ${result.timings_ms.retrieval} ms · answer ${result.timings_ms.answer} ms`}
              {" · "}index v{result.index_version} · answerer: {result.provider.provider}
            </span>
          </div>
          {result.status === "not_found" ? (
            <div className="answer" data-testid="answer-text">{result.answer}</div>
          ) : (
            <div data-testid="answer-text">
              {result.claims.filter((c) => c.role !== "gap").map((c, i) => (
                <div key={i} className={`claim ${c.role}`}>
                  {c.role === "qualifier" && <span className="badge b-info" style={{ marginRight: 6 }}>context</span>}
                  {c.role === "related" && <span className="badge b-warn" style={{ marginRight: 6 }}>other value</span>}
                  {c.text}
                  {c.citations.map((n) => (
                    <button key={n} className="cite" onClick={() => byN.get(n) && open(byN.get(n)!)} aria-label={`Open citation ${n}`}>{n}</button>
                  ))}
                </div>
              ))}
            </div>
          )}
          {result.explanation && <div className="alert info small">{result.explanation}</div>}
          {result.citations.length > 0 && (
            <div>
              <h3>Citations</h3>
              {result.citations.map((c) => (
                <div key={c.n} className="citation-card" data-testid="citation">
                  <div className="row">
                    <span className="cite">{c.n}</span>
                    <strong className="grow">{c.filename}</strong>
                    <span className="small muted">page {c.page_no}{c.section ? ` · ${c.section}` : ""}</span>
                    <button onClick={() => open(c)}>View evidence</button>
                  </div>
                  <div className="small" style={{ marginTop: 6 }}>{c.quote}</div>
                </div>
              ))}
            </div>
          )}
          <details data-testid="trace">
            <summary>Retrieval trace ({result.retrieval.ranked.length} ranked candidates)</summary>
            <div className="small stack" style={{ marginTop: 8 }}>
              <div>
                Method: {result.retrieval.method} · candidates {Object.entries(result.retrieval.candidates).map(([k, v]) => `${k} ${v}`).join(", ")}
                {result.retrieval.identifiers.length > 0 && <> · exact identifiers: <code>{result.retrieval.identifiers.join(", ")}</code></>}
              </div>
              {result.retrieval.selection && <div className="muted">Order = final selection ({result.retrieval.selection}).</div>}
              <table className="data">
                <thead><tr><th>#</th><th>Document / page</th><th>Section</th><th>Kind</th><th className="num">Score</th><th>Ranks</th></tr></thead>
                <tbody>
                  {result.retrieval.ranked.map((h, i) => (
                    <tr key={h.chunk_id}>
                      <td>{i + 1}</td><td>{h.filename} · p.{h.page_no}</td><td>{h.section ?? ""}</td><td>{h.kind}</td>
                      <td className="num">{h.score.toFixed(4)}</td>
                      <td>{Object.entries(h.ranks).map(([k, r]) => `${k} #${r.rank}`).join(", ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {result.retrieval.rejected_claims.length > 0 && (
                <div className="alert warn">Rejected by grounding check: {result.retrieval.rejected_claims.map((r) => r.reason).join("; ")}</div>
              )}
            </div>
          </details>
        </div>
      )}
    </div>
  );
}
