import { useEffect, useState } from "react";
import { api, docBase } from "../api";
import type { EvidenceTarget, LayoutLine, PageFull } from "../types";
import { ErrorBox } from "./ui";

/**
 * Opens the ORIGINAL page image through the authorized endpoint
 *   GET /api/clients/{client}/documents/{doc}/pages/{n}/image
 * and highlights the evidence: the cited region (bbox) plus the individual source lines.
 * Boxes are normalised 0..1 on the served (rotation-corrected) image, so they are drawn as
 * percentages and stay aligned at any display size.
 */
export function EvidenceViewer({ clientId, target, onClose }: { clientId: string; target: EvidenceTarget; onClose: () => void }) {
  const base = docBase(clientId, target.documentId);
  const [page, setPage] = useState<PageFull | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [imgError, setImgError] = useState(false);
  const [imgLoaded, setImgLoaded] = useState(false);

  useEffect(() => {
    api<PageFull>(`${base}/pages/${target.pageNo}`).then(setPage).catch(setError);
  }, [base, target.pageNo]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const lines: LayoutLine[] = (page?.layout.lines ?? []).filter((l) => target.lineIds.includes(l.id));
  const box = (b: number[]) => ({
    left: `${b[0] * 100}%`, top: `${b[1] * 100}%`, width: `${(b[2] - b[0]) * 100}%`, height: `${(b[3] - b[1]) * 100}%`,
  });

  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" role="dialog" aria-label="Evidence viewer" onClick={(e) => e.stopPropagation()}>
        <header>
          <div className="grow">
            <strong>{target.title}</strong>
            <div className="small muted">
              {target.filename} · page {target.pageNo}
              {target.section ? ` · ${target.section}` : ""}
            </div>
          </div>
          <a className="small" href={`${base}/file`} target="_blank" rel="noreferrer">Open original file</a>
          <button onClick={onClose} aria-label="Close">Close</button>
        </header>
        <div className="body">
          <div className="scroll">
            {imgError ? (
              <div className="alert bad" role="alert">The page image could not be loaded (not found or access denied).</div>
            ) : (
              <div className="pageimg" data-testid="evidence-page">
                <img
                  src={`${base}/pages/${target.pageNo}/image`}
                  alt={`${target.filename} page ${target.pageNo}`}
                  onLoad={() => setImgLoaded(true)}
                  onError={() => setImgError(true)}
                />
                {imgLoaded && target.bbox && <div className="hl" data-testid="evidence-highlight" style={box(target.bbox)} />}
                {imgLoaded && lines.map((l) => <div key={l.id} className="hl line" style={box(l.bbox)} />)}
              </div>
            )}
          </div>
          <aside className="stack">
            {target.quote && (
              <div>
                <h3>Supporting text</h3>
                <blockquote className="claim" style={{ margin: 0 }}>{target.quote}</blockquote>
              </div>
            )}
            <div>
              <h3>Source lines</h3>
              <ErrorBox error={error} />
              {lines.length === 0 && !error && <div className="muted small">{page ? "No individual lines recorded for this evidence." : "Loading…"}</div>}
              {lines.map((l) => (
                <div key={l.id} className="small" style={{ marginTop: 6 }}>
                  <code className="muted">{l.id}</code> {l.text}
                </div>
              ))}
            </div>
            {target.bbox && (
              <div className="small muted">
                Region (normalised x0, y0, x1, y1): <code>{target.bbox.map((v) => v.toFixed(3)).join(", ")}</code>
              </div>
            )}
          </aside>
        </div>
      </div>
    </div>
  );
}
