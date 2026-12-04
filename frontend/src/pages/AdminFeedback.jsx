import React, { useEffect, useState } from "react";
import { api } from "../api/client.js";
import Layout from "../components/Layout.jsx";

export default function AdminFeedback() {
  const [feedback, setFeedback] = useState([]);
  const [stats, setStats] = useState({ summary: {}, recent: [] });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([api("/admin/feedback"), api("/admin/stats")])
      .then(([fb, st]) => {
        setFeedback(fb.feedback || []);
        setStats(st);
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  const summary = stats.summary || {};
  const thumbsUp = feedback.filter((f) => f.rating === 1).length;
  const thumbsDown = feedback.filter((f) => f.rating === -1).length;

  return (
    <Layout>
      <div className="page-container">
        <h2 style={{ marginTop: 0 }}>Feedback & Usage Metrics</h2>
        {error && <div className="toast toast-error">{error}</div>}

        <div className="kpi-grid">
          <div className="kpi-card">
            <div className="kpi-label">Total Questions Answered</div>
            <div className="kpi-val">{summary.total_queries ?? 0}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Avg Retrieval Latency</div>
            <div className="kpi-val">{summary.avg_retrieval_ms ?? 0} ms</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Avg LLM Latency</div>
            <div className="kpi-val">{summary.avg_llm_ms ?? 0} ms</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Total LLM Cost</div>
            <div className="kpi-val">${Number(summary.total_cost_usd ?? 0).toFixed(4)}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Feedback (Up / Down)</div>
            <div className="kpi-val">{thumbsUp} / {thumbsDown}</div>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 22 }}>
          <h3 style={{ marginTop: 0, fontSize: 16 }}>User Feedback</h3>
          {loading ? (
            <p>Loading...</p>
          ) : feedback.length === 0 ? (
            <p style={{ color: "#64748b", fontSize: 13 }}>No feedback submitted yet.</p>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>User</th>
                    <th>Rating</th>
                    <th>Comment</th>
                    <th>Question</th>
                    <th>Answer</th>
                  </tr>
                </thead>
                <tbody>
                  {feedback.map((f) => (
                    <tr key={f.id}>
                      <td style={{ whiteSpace: "nowrap" }}>
                        {new Date(f.created_at).toLocaleString()}
                      </td>
                      <td>{f.user_email}</td>
                      <td>
                        <span className={`badge ${f.rating === 1 ? "badge-ready" : "badge-failed"}`}>
                          {f.rating === 1 ? "Thumbs Up" : "Thumbs Down"}
                        </span>
                      </td>
                      <td>{f.comment || "—"}</td>
                      <td>{f.question || "—"}</td>
                      <td style={{ maxWidth: 340 }}>
                        {(f.answer || "").slice(0, 180)}
                        {(f.answer || "").length > 180 ? "..." : ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="card">
          <h3 style={{ marginTop: 0, fontSize: 16 }}>Query Latency & Cost Log</h3>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>User</th>
                  <th>Question</th>
                  <th>Found</th>
                  <th>Retrieval</th>
                  <th>LLM</th>
                  <th>Tokens (in/out)</th>
                  <th>Cost</th>
                </tr>
              </thead>
              <tbody>
                {(stats.recent || []).map((r) => (
                  <tr key={r.message_id}>
                    <td style={{ whiteSpace: "nowrap" }}>{new Date(r.created_at).toLocaleString()}</td>
                    <td>{r.user_email}</td>
                    <td style={{ maxWidth: 300 }}>{r.question}</td>
                    <td>
                      <span className={`badge ${r.found_answer ? "badge-ready" : "badge-queued"}`}>
                        {r.found_answer ? "Yes" : "Not found"}
                      </span>
                    </td>
                    <td>{r.retrieval_ms} ms</td>
                    <td>{r.llm_ms} ms</td>
                    <td>{r.tokens_in} / {r.tokens_out}</td>
                    <td>${Number(r.cost_usd || 0).toFixed(5)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </Layout>
  );
}
