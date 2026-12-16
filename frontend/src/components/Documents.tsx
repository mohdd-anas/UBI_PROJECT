import { useRef, useState } from "react";
import { ApiError, clientBase, docBase, post } from "../api";
import type { DocumentSummary, UploadResult } from "../types";
import { ErrorBox, StatusBadge, fmtBytes } from "./ui";

const ACCEPT = ".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg";

export function Documents({ clientId, documents, error, selectedId, onSelect, onChanged }: {
  clientId: string;
  documents: DocumentSummary[] | null;
  error: unknown;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onChanged: () => void;
}) {
  const [uploading, setUploading] = useState(false);
  const [results, setResults] = useState<UploadResult[] | null>(null);
  const [uploadError, setUploadError] = useState<unknown>(null);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  async function upload(files: FileList | File[]) {
    const list = Array.from(files);
    if (!list.length) return;
    const form = new FormData();
    list.forEach((f) => form.append("files", f, f.name));
    setUploading(true);
    setUploadError(null);
    try {
      const r = await post<{ results: UploadResult[] }>(`${clientBase(clientId)}/documents`, form);
      setResults(r.results);
    } catch (e) {
      // a whole-request rejection (e.g. 413 too many files) still lists per-file results when present
      const d = e instanceof ApiError ? (e.detail as { results?: UploadResult[] } | null) : null;
      if (d?.results) setResults(d.results);
      else setUploadError(e);
    } finally {
      setUploading(false);
      if (input.current) input.current.value = "";
      onChanged();
    }
  }

  async function retry(id: string) {
    try {
      await post(`${docBase(clientId, id)}/retry`);
    } catch (e) {
      setUploadError(e);
    }
    onChanged();
  }

  return (
    <div className="panel stack">
      <h2>Documents</h2>
      <div
        className={`dropzone${over ? " over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files); }}
      >
        <div>Drop PDF, PNG or JPEG files here, or</div>
        <input ref={input} type="file" multiple accept={ACCEPT} aria-label="Choose files to upload"
          onChange={(e) => e.target.files && upload(e.target.files)} disabled={uploading} style={{ marginTop: 8 }} />
        {uploading && <div className="small" style={{ marginTop: 6 }}>Uploading…</div>}
      </div>
      <ErrorBox error={uploadError} />
      {results && (
        <div className="small" data-testid="upload-results">
          {results.map((r, i) => (
            <div key={i}>
              <span className={`badge ${r.outcome === "created" ? "b-ok" : r.outcome === "duplicate" ? "b-info" : "b-bad"}`}>{r.outcome}</span>{" "}
              {r.filename}
              {r.outcome === "duplicate" && <span className="muted"> — same bytes as {r.duplicate_of_filename ?? "an existing document"}; not processed again</span>}
              {r.outcome === "rejected" && <span className="muted"> — {r.detail ?? r.reason}</span>}
            </div>
          ))}
        </div>
      )}
      <ErrorBox error={error} />
      {documents && documents.length === 0 && <div className="muted">No documents in this workspace yet.</div>}
      <ul className="doclist" data-testid="document-list">
        {documents?.map((d) => (
          <li key={d.document_id} className={d.document_id === selectedId ? "selected" : ""} onClick={() => onSelect(d.document_id)}
            data-filename={d.filename}>
            <div className="row">
              <span className="name grow">{d.filename}</span>
              <StatusBadge doc={d} />
            </div>
            <div className="small muted">
              {d.page_count ? `${d.page_count} page${d.page_count > 1 ? "s" : ""} · ` : ""}{fmtBytes(d.size_bytes)}
              {d.status === "READY" && " · searchable"}
            </div>
            {d.status === "FAILED" && (
              <div className="small" style={{ marginTop: 6 }}>
                <div style={{ color: "var(--bad)" }}>{d.error_code}: {d.error_message}</div>
                {d.retryable ? (
                  <button style={{ marginTop: 6 }} onClick={(e) => { e.stopPropagation(); retry(d.document_id); }}>Retry</button>
                ) : (
                  <div className="muted">Not retryable — the file itself cannot be processed; upload a corrected file.</div>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
