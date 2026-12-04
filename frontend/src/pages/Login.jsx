import React, { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, setAuth } from "../api/client.js";

const DEMO_ACCOUNTS = [
  { email: "admin@demo", pass: "admin123", label: "Admin", desc: "Upload, replace, feedback" },
  { email: "eng1@demo", pass: "eng123", label: "Engineer (PKG-1)", desc: "Sees all + PKG-1" },
  { email: "eng2@demo", pass: "eng123", label: "Engineer (PKG-2)", desc: "Sees all + PKG-2" },
  { email: "ho@demo", pass: "ho123", label: "Head Office", desc: "Sees all packages" },
];

export default function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const navigate = useNavigate();

  const submit = async (e, overrideEmail, overridePass) => {
    if (e) e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await api("/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: overrideEmail ?? email,
          password: overridePass ?? password,
        }),
      });
      setAuth(res.access_token, res.user);
      navigate(res.user.role === "admin" ? "/admin/documents" : "/chat");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-wrap">
      <div className="login-card">
        <h2 style={{ margin: "0 0 6px" }}>Project Document Assistant</h2>
        <p style={{ margin: "0 0 20px", fontSize: 13, color: "#64748b" }}>
          Cited RAG over NH-44 project contracts, specs, circulars, and minutes.
        </p>

        {error && <div className="toast toast-error">{error}</div>}

        <form onSubmit={submit}>
          <div className="field">
            <label>Email</label>
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="eng1@demo"
              required
            />
          </div>
          <div className="field">
            <label>Password</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              required
            />
          </div>
          <button className="btn btn-primary" style={{ width: "100%", padding: "10px" }} disabled={loading}>
            {loading ? "Signing in..." : "Sign in"}
          </button>
        </form>

        <div style={{ marginTop: 20, borderTop: "1px solid #e2e8f0", paddingTop: 14 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: "#475569" }}>Quick demo login</div>
          <div className="demo-grid">
            {DEMO_ACCOUNTS.map((acc) => (
              <button
                key={acc.email}
                type="button"
                className="demo-btn"
                onClick={() => {
                  setEmail(acc.email);
                  setPassword(acc.pass);
                  submit(null, acc.email, acc.pass);
                }}
              >
                <div style={{ fontWeight: 700 }}>{acc.label}</div>
                <div style={{ color: "#64748b" }}>{acc.email} · {acc.desc}</div>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
