import React, { useEffect, useMemo, useState } from "react";
import { api, apiUrl, token } from "../api/client.js";
import Layout from "../components/Layout.jsx";

const DOC_TYPES = [
  { value: "contract_conditions", label: "Contract Conditions" },
  { value: "technical_specification", label: "Technical Specification" },
  { value: "quality_manual", label: "Quality Manual" },
  { value: "circular", label: "Circular (Amendment)" },
  { value: "minutes", label: "Minutes of Meeting" },
  { value: "other", label: "Other" },
];

const isPending = (d) => !d.is_current && (d.status === "queued" || d.status === "processing");

export default function AdminDocuments() {
  const [docs, setDocs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Upload form
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState("");
  const [docType, setDocType] = useState("technical_specification");
  const [issueDate, setIssueDate] = useState("");
  const [effectiveDate, setEffectiveDate] = useState("");
  const [pkg, setPkg] = useState("all");
  const [amendsGroupId, setAmendsGroupId] = useState("");
  const [amendsClause, setAmendsClause] = useState("");
  const [uploading, setUploading] = useState(false);
  const [formKey, setFormKey] = useState(0); // remounting clears the file input

  // Replace modal
  const [replaceTarget, setReplaceTarget] = useState(null);
  const [replaceFile, setReplaceFile] = useState(null);
  const [replaceEffDate, setReplaceEffDate] = useState("");
  const [replaceTitle, setReplaceTitle] = useState("");
  const [replacePkg, setReplacePkg] = useState("");
  const [replacing, setReplacing] = useState(false);

  const loadDocs = async () => {
    try {
      const res = await api("/documents");
      setDocs(res.documents || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadDocs();
  }, []);

  const hasActiveJobs = useMemo(
    () => docs.some((d) => d.status === "queued" || d.status === "processing"),
    [docs]
  );

  useEffect(() => {
    if (!hasActiveJobs) return;
    const timer = setInterval(loadDocs, 2000);
    return () => clearInterval(timer);
  }, [hasActiveJobs]);

  const targetCandidates = useMemo(
    () => docs.filter((d) => d.is_current && d.doc_type !== "circular"),
    [docs]
  );

  const handleUpload = async (e) => {
    e.preventDefault();
    setError("");
    setNotice("");
    if (!file) {
      setError("Please select a PDF file");
      return;
    }
    const fd = new FormData();
    fd.append("file", file);
    fd.append("title", title);
    fd.append("doc_type", docType);
    if (issueDate) fd.append("issue_date", issueDate);
    if (effectiveDate) fd.append("effective_date", effectiveDate);
    fd.append("package", pkg || "all");
    if (docType === "circular") {
      fd.append("amends_group_id", amendsGroupId);
      fd.append("amends_clause", amendsClause);
    }

    setUploading(true);
    try {
      await api("/documents", { method: "POST", body: fd });
      setNotice("Document queued for background indexing.");
      setFile(null);
      setTitle("");
      setAmendsClause("");
      setFormKey((k) => k + 1);
      await loadDocs();
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  };

  const handleReplace = async (e) => {
    e.preventDefault();
    if (!replaceTarget || !replaceFile) return;
    setError("");
    setNotice("");
    setReplacing(true);
    try {
      const fd = new FormData();
      fd.append("file", replaceFile);
      if (replaceEffDate) fd.append("effective_date", replaceEffDate);
      if (replaceTitle.trim()) fd.append("title", replaceTitle.trim());
      if (replacePkg.trim()) fd.append("package", replacePkg.trim());
      await api(`/documents/${replaceTarget.id}/replace`, { method: "POST", body: fd });
      setNotice(`Uploaded v${replaceTarget.version + 1} for "${replaceTarget.title}". Indexing in background...`);
      setReplaceTarget(null);
      setReplaceFile(null);
      setReplaceEffDate("");
      await loadDocs();
    } catch (err) {
      setError(err.message);
    } finally {
      setReplacing(false);
    }
  };

  const openPdf = async (doc) => {
    // Open the tab synchronously, otherwise the browser treats it as a blocked pop-up
    const tab = window.open("", "_blank");
    const res = await fetch(apiUrl(`/documents/${doc.id}/file`), {
      headers: { Authorization: `Bearer ${token()}` },
    });
    if (!res.ok || !tab) {
      tab?.close();
      setError("Could not open the PDF");
      return;
    }
    tab.location.href = URL.createObjectURL(await res.blob());
  };

  return (
    <Layout>
      <div className="page-container">
        <h2 style={{ marginTop: 0 }}>Document Repository & Indexing</h2>

        {error && <div className="toast toast-error">{error}</div>}
        {notice && <div className="toast toast-ok">{notice}</div>}

        <div className="card" style={{ marginBottom: 22 }}>
          <h3 style={{ marginTop: 0, fontSize: 16 }}>Upload New Document</h3>
          <form key={formKey} onSubmit={handleUpload}>
            <div className="grid-form">
              <div className="field">
                <label>PDF File *</label>
                <input
                  type="file"
                  accept="application/pdf"
                  onChange={(e) => setFile(e.target.files?.[0] || null)}
                  required
                />
              </div>
              <div className="field">
                <label>Document Title *</label>
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="e.g. Circular 07/2025"
                  required
                />
              </div>
              <div className="field">
                <label>Document Type *</label>
                <select value={docType} onChange={(e) => setDocType(e.target.value)}>
                  {DOC_TYPES.map((dt) => (
                    <option key={dt.value} value={dt.value}>{dt.label}</option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label>Package</label>
                <input
                  value={pkg}
                  onChange={(e) => setPkg(e.target.value)}
                  placeholder="all, PKG-1, PKG-2"
                />
              </div>
              <div className="field">
                <label>Issue Date</label>
                <input type="date" value={issueDate} onChange={(e) => setIssueDate(e.target.value)} />
              </div>
              <div className="field">
                <label>Effective Date{docType === "circular" ? " *" : ""}</label>
                <input
                  type="date"
                  value={effectiveDate}
                  onChange={(e) => setEffectiveDate(e.target.value)}
                  required={docType === "circular"}
                />
              </div>

              {docType === "circular" && (
                <>
                  <div className="field">
                    <label>Amends Document *</label>
                    <select
                      value={amendsGroupId}
                      onChange={(e) => setAmendsGroupId(e.target.value)}
                      required
                    >
                      <option value="">Select target document...</option>
                      {targetCandidates.map((d) => (
                        <option key={d.doc_group_id} value={d.doc_group_id}>
                          {d.title}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>Amends Clause *</label>
                    <input
                      value={amendsClause}
                      onChange={(e) => setAmendsClause(e.target.value)}
                      placeholder="e.g. 4.12.3"
                      required
                    />
                  </div>
                </>
              )}
            </div>
            <button className="btn btn-primary" disabled={uploading}>
              {uploading ? "Uploading..." : "Upload & Queue Indexing"}
            </button>
          </form>
        </div>

        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 style={{ margin: 0, fontSize: 16 }}>
              Documents ({docs.length}) {hasActiveJobs && <span className="badge badge-processing">Auto-refreshing...</span>}
            </h3>
            <button className="btn btn-sm" onClick={loadDocs}>Refresh</button>
          </div>

          {loading ? (
            <p>Loading documents...</p>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Title</th>
                    <th>Version</th>
                    <th>Type</th>
                    <th>Package</th>
                    <th>Effective</th>
                    <th>Pages</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {docs.map((d) => (
                    <tr key={d.id} style={{ opacity: d.is_current ? 1 : 0.65 }}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{d.title}</div>
                        <div style={{ fontSize: 11, color: "#64748b" }}>{d.original_filename}</div>
                        {d.amends_clause && (
                          <div style={{ fontSize: 11, color: "#1d4ed8" }}>
                            Amends {d.amends_title ? `${d.amends_title}, ` : ""}clause {d.amends_clause}
                          </div>
                        )}
                      </td>
                      <td>
                        <span className="badge badge-neutral">
                          v{d.version}{d.version > 1 ? ` (replaces v${d.version - 1})` : ""}
                        </span>
                        {!d.is_current && (
                          <div style={{ fontSize: 11, color: "#64748b", marginTop: 2 }}>
                            {isPending(d) ? "Pending (old version still serving)" : d.status === "failed" ? "Not in use" : "Superseded"}
                          </div>
                        )}
                      </td>
                      <td>{d.doc_type}</td>
                      <td>{d.package}</td>
                      <td>{d.effective_date || "—"}</td>
                      <td>{d.page_count ?? "—"}</td>
                      <td>
                        <span className={`badge badge-${d.status}`}>{d.status}</span>
                        {d.status_reason && (
                          <div style={{ fontSize: 11, color: "#b91c1c", marginTop: 4 }}>{d.status_reason}</div>
                        )}
                      </td>
                      <td style={{ display: "flex", gap: 6 }}>
                        <button className="btn btn-sm" onClick={() => openPdf(d)}>View</button>
                        {d.is_current && (
                          <button
                            className="btn btn-sm btn-primary"
                            disabled={docs.some((o) => o.doc_group_id === d.doc_group_id && isPending(o))}
                            onClick={() => {
                              setReplaceTitle(d.title);
                              setReplacePkg(d.package);
                              setReplaceTarget(d);
                              setReplaceEffDate(d.effective_date || "");
                            }}
                          >
                            Replace
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {replaceTarget && (
          <div className="modal-backdrop">
            <div className="modal-card">
              <h3 style={{ marginTop: 0 }}>Replace "{replaceTarget.title}"</h3>
              <p style={{ fontSize: 13, color: "#64748b" }}>
                Current version v{replaceTarget.version} continues serving until v{replaceTarget.version + 1} finishes indexing, then swaps atomically and deletes old chunks.
              </p>
              <form onSubmit={handleReplace}>
                <div className="field">
                  <label>Corrected PDF File *</label>
                  <input
                    type="file"
                    accept="application/pdf"
                    onChange={(e) => setReplaceFile(e.target.files?.[0] || null)}
                    required
                  />
                </div>
                <div className="field">
                  <label>Title</label>
                  <input value={replaceTitle} onChange={(e) => setReplaceTitle(e.target.value)} />
                </div>
                <div className="field">
                  <label>Package</label>
                  <input value={replacePkg} onChange={(e) => setReplacePkg(e.target.value)} />
                </div>
                <div className="field">
                  <label>Effective Date (optional)</label>
                  <input
                    type="date"
                    value={replaceEffDate}
                    onChange={(e) => setReplaceEffDate(e.target.value)}
                  />
                </div>
                <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      setReplaceTarget(null);
                      setReplaceFile(null);
                    }}
                  >
                    Cancel
                  </button>
                  <button className="btn btn-primary" disabled={replacing}>
                    {replacing ? "Uploading..." : "Upload Replacement"}
                  </button>
                </div>
              </form>
            </div>
          </div>
        )}
      </div>
    </Layout>
  );
}
