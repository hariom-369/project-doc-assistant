import React, { useEffect, useMemo, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import workerSrc from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import { api, apiUrl, token } from "../api/client.js";

pdfjs.GlobalWorkerOptions.workerSrc = workerSrc;

export default function PdfViewerPane({ target, onClose }) {
  const [numPages, setNumPages] = useState(null);
  const [pageNumber, setPageNumber] = useState(target?.page || 1);
  const [scale, setScale] = useState(1.0);
  const [highlight, setHighlight] = useState(null);
  const [loadingHl, setLoadingHl] = useState(false);
  const [hlError, setHlError] = useState("");

  useEffect(() => {
    if (!target) return;
    setPageNumber(target.page || 1);
    setHighlight(null);
    setHlError("");
    if (!target.chunk_id) return;
    let cancelled = false;
    setLoadingHl(true);
    api(`/documents/chunks/${target.chunk_id}/highlight`)
      .then((res) => {
        if (!cancelled) {
          setHighlight(res);
          if (res.page) setPageNumber(res.page);
        }
      })
      .catch(() => {
        if (!cancelled) setHlError("This passage is no longer available (the document may have been replaced).");
      })
      .finally(() => {
        if (!cancelled) setLoadingHl(false);
      });
    return () => {
      cancelled = true;
    };
  }, [target]);

  const fileConfig = useMemo(() => {
    if (!target?.document_id) return null;
    return {
      url: apiUrl(`/documents/${target.document_id}/file`),
      httpHeaders: { Authorization: `Bearer ${token()}` },
    };
  }, [target?.document_id]);

  if (!target || !fileConfig) return null;

  const rects = highlight && highlight.page === pageNumber ? highlight.rects || [] : [];
  const pageW = highlight?.page_width || 595;
  const pageH = highlight?.page_height || 842;

  return (
    <aside className="pdf-pane">
      <div className="pdf-toolbar">
        <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          <strong>{target.document}</strong> · p.{pageNumber}
          {loadingHl && <span style={{ color: "#94a3b8", marginLeft: 6 }}>(locating...)</span>}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <button
            className="btn btn-sm btn-ghost-light"
            disabled={pageNumber <= 1}
            onClick={() => setPageNumber((p) => Math.max(1, p - 1))}
          >
            Prev
          </button>
          <span style={{ fontSize: 12, color: "#cbd5e1" }}>
            {pageNumber}/{numPages || "?"}
          </span>
          <button
            className="btn btn-sm btn-ghost-light"
            disabled={numPages && pageNumber >= numPages}
            onClick={() => setPageNumber((p) => (numPages ? Math.min(numPages, p + 1) : p + 1))}
          >
            Next
          </button>
          <button
            className="btn btn-sm btn-ghost-light"
            onClick={() => setScale((s) => Math.max(0.6, +(s - 0.15).toFixed(2)))}
          >
            -
          </button>
          <span style={{ fontSize: 12 }}>{Math.round(scale * 100)}%</span>
          <button
            className="btn btn-sm btn-ghost-light"
            onClick={() => setScale((s) => Math.min(2.0, +(s + 0.15).toFixed(2)))}
          >
            +
          </button>
          <button className="btn btn-sm btn-ghost-light" onClick={onClose}>
            Close
          </button>
        </div>
      </div>

      {hlError && <div className="pdf-note">{hlError}</div>}
      <div className="pdf-scroll">
        <div className="pdf-page-wrap">
          <Document
            key={target.document_id}
            file={fileConfig}
            onLoadSuccess={({ numPages: n }) => setNumPages(n)}
            loading={<div style={{ padding: 24 }}>Loading PDF...</div>}
            error={<div style={{ padding: 24, color: "#fca5a5" }}>Unable to load PDF.</div>}
          >
            <Page pageNumber={pageNumber} width={Math.round(520 * scale)} />
          </Document>

          {rects.map((r, i) => (
            <div
              key={i}
              className="pdf-highlight-rect"
              style={{
                left: `${(r.x0 / pageW) * 100}%`,
                top: `${(r.y0 / pageH) * 100}%`,
                width: `${((r.x1 - r.x0) / pageW) * 100}%`,
                height: `${((r.y1 - r.y0) / pageH) * 100}%`,
              }}
            />
          ))}
        </div>
      </div>
    </aside>
  );
}
