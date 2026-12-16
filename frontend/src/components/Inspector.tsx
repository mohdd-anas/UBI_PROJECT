import { useEffect, useState } from "react";
import { ApiError, api, docBase } from "../api";
import type { DocumentDetail, Evidence, EvidenceTarget, Field, LayoutFlag, PageFull, Structured } from "../types";
import { ErrorBox, FieldValue, ReviewBadge, Spinner, StatusBadge, Value } from "./ui";

type Open = (t: EvidenceTarget) => void;

const PARTY_LABEL: Record<string, string> = {
  seller: "Seller / supplier", bill_to: "Bill to", ship_to: "Ship to", manufacturer: "Manufacturer", gst_registrant: "GST registrant",
};
const FIELD_LABEL: Record<string, string> = {
  invoice_number: "Document number", invoice_date: "Date", currency: "Currency", original_reference: "Original invoice ref.",
  purchase_order: "Purchase order",
};
const TOTAL_LABEL: Record<string, string> = {
  subtotal: "Subtotal / net", taxes: "Tax", tax_total: "Tax total", charges: "Other charges", total: "Total / amount due",
  page_subtotals: "Page subtotals",
};

export function Inspector({ clientId, doc, onOpenEvidence, version }: {
  clientId: string; doc: DocumentDetail | null; onOpenEvidence: Open; version: string;
}) {
  const [tab, setTab] = useState<"structured" | "pages" | "history">("structured");
  if (!doc) return <div className="panel muted">Select a document to inspect it.</div>;
  const base = docBase(clientId, doc.document_id);
  const extracted = doc.completed_stages.includes("extract");
  return (
    <div className="panel" data-testid="inspector">
      <div className="row wrap" style={{ marginBottom: 10 }}>
        <h2 className="grow" style={{ margin: 0, wordBreak: "break-all" }}>{doc.filename}</h2>
        <StatusBadge doc={doc} />
        {extracted && (
          <a href={`${base}/extraction?download=true`} data-testid="json-export"><button>Download JSON export</button></a>
        )}
      </div>
      {doc.status === "FAILED" && (
        <div className="alert bad" style={{ marginBottom: 10 }} data-testid="failure">
          Failed during <strong>{doc.failed_stage}</strong>: {doc.error_code} — {doc.error_message}
          {doc.retryable ? " (retry is available in the document list)" : " (not retryable: upload a corrected file)"}
        </div>
      )}
      <div className="tabs">
        <button className={tab === "structured" ? "active" : ""} onClick={() => setTab("structured")}>Structured data</button>
        <button className={tab === "pages" ? "active" : ""} onClick={() => setTab("pages")}>Pages &amp; transcription</button>
        <button className={tab === "history" ? "active" : ""} onClick={() => setTab("history")}>Processing history</button>
      </div>
      {tab === "structured" && <StructuredView key={doc.document_id + version} base={base} doc={doc} onOpen={onOpenEvidence} />}
      {tab === "pages" && <PagesView key={doc.document_id} base={base} doc={doc} onOpen={onOpenEvidence} />}
      {tab === "history" && (
        <table className="data">
          <thead><tr><th>When</th><th>Event</th><th>Stage</th><th>Attempt</th><th>Detail</th></tr></thead>
          <tbody>
            {doc.events.map((e, i) => (
              <tr key={i}>
                <td className="small">{new Date(e.at).toLocaleTimeString()}</td><td>{e.event}</td><td>{e.stage ?? ""}</td>
                <td>{e.attempt}</td><td className="small">{typeof e.detail === "string" ? e.detail : e.detail ? JSON.stringify(e.detail) : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function EvidenceLink({ ev, label, doc, onOpen }: { ev: Evidence | null | undefined; label: string; doc: DocumentDetail; onOpen: Open }) {
  if (!ev) return null;
  return (
    <button className="link small" title={ev.text}
      onClick={() => onOpen({ documentId: doc.document_id, filename: doc.filename, pageNo: ev.page_no, bbox: ev.bbox,
        lineIds: ev.line_ids, title: label, quote: ev.text })}>
      p.{ev.page_no}
    </button>
  );
}

function StructuredView({ base, doc, onOpen }: { base: string; doc: DocumentDetail; onOpen: Open }) {
  const [s, setS] = useState<Structured | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    api<Structured>(`${base}/structured`).then(setS).catch(setError);
  }, [base]);
  if (error instanceof ApiError && error.status === 409)
    return <div className="muted">Structured data is not available yet ({doc.status === "FAILED" ? `failed in ${doc.failed_stage}` : "still processing"}).</div>;
  if (error) return <ErrorBox error={error} />;
  if (!s) return <Spinner />;

  const fieldRows = Object.entries(s.fields).filter(([, f]) => f && (f.value !== null || f.raw));
  const parties = Object.entries(s.parties).filter(([, p]) => p && (p.name || p.gstin));
  const isInvoiceLike = ["invoice", "credit_note"].includes(s.document_type.type);
  return (
    <div className="stack" data-testid="structured">
      <div className="row wrap">
        <span>Document type: <strong data-testid="doc-type">{s.document_type.type.replace("_", " ")}</strong></span>
        <span className={`badge ${s.document_type.confidence === "high" ? "b-ok" : "b-warn"}`}>{s.document_type.confidence} confidence</span>
        {s.needs_review && <span className="badge b-warn">needs review</span>}
      </div>

      {s.reconciliation.length > 0 && (
        <div>
          <h3>Reconciliation</h3>
          <table className="data" data-testid="reconciliation">
            <thead><tr><th>Check</th><th>Result</th><th className="num">Displayed</th><th className="num">Calculated</th><th className="num">Difference</th></tr></thead>
            <tbody>
              {s.reconciliation.map((c, i) => (
                <tr key={i}>
                  <td>{c.type.replace(/_/g, " ")}<div className="small muted">{c.detail}</div></td>
                  <td><span className={`badge ${c.status === "ok" ? "b-ok" : c.status === "mismatch" ? "b-bad" : "b-muted"}`}>{c.status}</span></td>
                  <td className="num">{c.displayed ?? "—"}</td><td className="num">{c.calculated ?? "—"}</td>
                  <td className="num">{c.difference ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {s.warnings.length > 0 && (
        <div>
          <h3>Warnings ({s.warnings.length})</h3>
          <div data-testid="warnings">
            {s.warnings.map((w, i) => (
              <div key={i} className={`alert ${w.severity === "warning" ? "bad" : w.severity === "info" ? "info" : "warn"}`} style={{ marginTop: 6 }}>
                <strong className="small">{w.code}</strong> <span className="small">{w.message}</span>{" "}
                {w.evidence?.[0] && <EvidenceLink ev={w.evidence[0]} label={w.code} doc={doc} onOpen={onOpen} />}
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="split">
        <div>
          <h3>Fields</h3>
          <table className="data"><tbody>
            {fieldRows.length === 0 && <tr><td className="muted">No header fields extracted.</td></tr>}
            {fieldRows.map(([k, f]) => (
              <tr key={k}><th>{FIELD_LABEL[k] ?? k.replace(/_/g, " ")}</th>
                <td><FieldValue f={f} /> <EvidenceLink ev={f.evidence} label={FIELD_LABEL[k] ?? k} doc={doc} onOpen={onOpen} /></td></tr>
            ))}
          </tbody></table>
        </div>
        <div>
          <h3>Parties</h3>
          <table className="data" data-testid="parties"><tbody>
            {parties.length === 0 && <tr><td className="muted">No parties identified.</td></tr>}
            {parties.map(([role, p]) => (
              <tr key={role}>
                <th>{PARTY_LABEL[role] ?? role}</th>
                <td>
                  <div><FieldValue f={p!.name} /> <EvidenceLink ev={p!.name?.evidence} label={`${PARTY_LABEL[role]} name`} doc={doc} onOpen={onOpen} /></div>
                  <div className="small">GSTIN: <GstinValue f={p!.gstin} /> <EvidenceLink ev={p!.gstin?.evidence} label={`${PARTY_LABEL[role]} GSTIN`} doc={doc} onOpen={onOpen} /></div>
                </td>
              </tr>
            ))}
          </tbody></table>
          <div className="small muted" style={{ marginTop: 4 }}>Each party is extracted separately; no value is copied between parties.</div>
        </div>
      </div>

      {isInvoiceLike && <Totals totals={s.totals} doc={doc} onOpen={onOpen} />}

      {s.line_items.length > 0 && (
        <div>
          <h3>Line items ({s.line_items.length})</h3>
          <div style={{ maxHeight: 420, overflow: "auto" }}>
            <table className="data" data-testid="line-items">
              <thead><tr><th>#</th><th>Description</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Amount</th><th>Page</th></tr></thead>
              <tbody>
                {s.line_items.map((li) => (
                  <tr key={li.index}>
                    <td>{li.index}</td>
                    <td>{li.description ?? <span className="null">not found</span>} <ReviewBadge status={li.status} />
                      {li.notes.length > 0 && <div className="small muted">{li.notes.join("; ")}</div>}</td>
                    <td className="num"><Value v={li.quantity} />{li.quantity && li.uom ? ` ${li.uom}` : ""}</td>
                    <td className="num"><Value v={li.unit_price} /></td>
                    <td className="num"><Value v={li.amount} /></td>
                    <td><EvidenceLink ev={li.evidence} label={`Line ${li.index}`} doc={doc} onOpen={onOpen} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {s.register && (
        <div><h3>Register</h3><pre className="small">{JSON.stringify(s.register, null, 2)}</pre></div>
      )}
    </div>
  );
}

function GstinValue({ f }: { f: Field | null }) {
  if (!f || !f.value) return <span className="null">not found</span>;
  const problems = f.checks?.problems ?? [];
  return (
    <>
      <span className="mono">{f.value}</span> <ReviewBadge status={f.status} />
      {problems.length > 0 && <div className="small" style={{ color: "var(--warn)" }}>Kept as read, not corrected: {problems.join("; ")}</div>}
    </>
  );
}

function Totals({ totals, doc, onOpen }: { totals: Structured["totals"]; doc: DocumentDetail; onOpen: Open }) {
  const order = ["subtotal", "taxes", "tax_total", "charges", "total", "page_subtotals"];
  return (
    <div>
      <h3>Totals</h3>
      <table className="data" data-testid="totals" style={{ maxWidth: 640 }}><tbody>
        {order.map((k) => {
          const v = totals[k];
          const list = Array.isArray(v) ? v : v ? [v] : [];
          if (k !== "total" && k !== "subtotal" && list.length === 0) return null;
          return (
            <tr key={k}><th>{TOTAL_LABEL[k]}</th>
              <td className="num">
                {list.length === 0 ? <span className="null">not found</span> : list.map((f, i) => (
                  <div key={i}>{f.label && list.length > 1 ? <span className="muted small">{f.label} </span> : null}<FieldValue f={f} />{" "}
                    <EvidenceLink ev={f.evidence} label={TOTAL_LABEL[k]} doc={doc} onOpen={onOpen} /></div>
                ))}
              </td></tr>
          );
        })}
      </tbody></table>
    </div>
  );
}

function PagesView({ base, doc, onOpen }: { base: string; doc: DocumentDetail; onOpen: Open }) {
  const [pageNo, setPageNo] = useState(1);
  const [page, setPage] = useState<PageFull | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    setPage(null);
    setError(null);
    api<PageFull>(`${base}/pages/${pageNo}`).then(setPage).catch(setError);
  }, [base, pageNo]);
  if (!doc.pages.length) return <div className="muted">No pages extracted.</div>;
  const flags: LayoutFlag[] = page?.layout.flags ?? [];
  return (
    <div className="stack">
      <div className="row wrap">
        <label className="small">Page</label>
        <select value={pageNo} onChange={(e) => setPageNo(Number(e.target.value))} style={{ width: 90 }} aria-label="Page">
          {doc.pages.map((p) => <option key={p.page_no} value={p.page_no}>{p.page_no}</option>)}
        </select>
        {page && (
          <span className="small muted">
            method <strong>{page.method}</strong>
            {page.ocr_confidence !== null ? ` · OCR confidence ${Math.round(page.ocr_confidence)}` : ""}
            {page.rotation_applied ? ` · rotated ${page.rotation_applied}°` : ""}
            {page.flagged_regions ? ` · ${page.flagged_regions} flagged region(s)` : ""}
          </span>
        )}
      </div>
      <ErrorBox error={error} />
      {page?.warnings?.map((w, i) => <div key={i} className="alert warn small">{w.code}: {w.message}</div>)}
      {page && (
        <div className="split">
          <div>
            <h3>Transcription</h3>
            <pre className="panel small" data-testid="transcription" style={{ maxHeight: 560, overflow: "auto" }}>{page.transcription}</pre>
          </div>
          <div>
            <h3>Page image · flagged regions</h3>
            <div className="pageimg">
              <img src={`${base}/pages/${pageNo}/image?max_px=1200`} alt={`page ${pageNo}`} />
              {flags.map((f) => (
                <div key={f.id} className={`flag ${f.status === "uncertain" ? "uncertain" : ""}`} title={`${f.status}: ${f.reason}`}
                  style={{ left: `${f.bbox[0] * 100}%`, top: `${f.bbox[1] * 100}%`, width: `${(f.bbox[2] - f.bbox[0]) * 100}%`, height: `${(f.bbox[3] - f.bbox[1]) * 100}%` }} />
              ))}
            </div>
            {flags.length > 0 && (
              <table className="data small" style={{ marginTop: 8 }}>
                <thead><tr><th>Status</th><th>Raw OCR (not trusted)</th><th>Reason</th><th /></tr></thead>
                <tbody>
                  {flags.map((f) => (
                    <tr key={f.id}>
                      <td><ReviewBadge status={f.status} /></td><td className="mono">{f.raw_text}</td><td>{f.reason}</td>
                      <td><button className="link" onClick={() => onOpen({ documentId: doc.document_id, filename: doc.filename, pageNo,
                        bbox: f.bbox, lineIds: f.line_id ? [f.line_id] : [], title: `Flagged region (${f.status})`, quote: f.raw_text })}>show</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
