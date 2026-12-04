import React from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { clearAuth, getStoredUser } from "../api/client.js";

export default function Layout({ children }) {
  const user = getStoredUser();
  const location = useLocation();
  const navigate = useNavigate();

  const handleLogout = () => {
    clearAuth();
    navigate("/login");
  };

  const pkgLabel =
    user?.role === "admin" || user?.role === "head_office"
      ? "All packages"
      : user?.packages?.length
      ? user.packages.join(", ")
      : "Public (all) only";

  return (
    <div>
      <header className="topbar">
        <div className="topbar-left">
          <div className="brand">
            <span>NH-44 Document Assistant</span>
          </div>
          <nav className="nav-links">
            <Link
              className={`nav-link ${location.pathname.startsWith("/chat") ? "active" : ""}`}
              to="/chat"
            >
              Chat
            </Link>
            {user?.role === "admin" && (
              <>
                <Link
                  className={`nav-link ${location.pathname === "/admin/documents" ? "active" : ""}`}
                  to="/admin/documents"
                >
                  Documents
                </Link>
                <Link
                  className={`nav-link ${location.pathname === "/admin/feedback" ? "active" : ""}`}
                  to="/admin/feedback"
                >
                  Feedback & Stats
                </Link>
              </>
            )}
          </nav>
        </div>
        <div className="topbar-right">
          {user && (
            <>
              <span className="pill">{user.role.replace("_", " ")}</span>
              <span className="pill">Access: {pkgLabel}</span>
              <span style={{ fontSize: 13, color: "#cbd5e1" }}>{user.email}</span>
              <button className="btn btn-sm btn-ghost-light" onClick={handleLogout}>
                Sign out
              </button>
            </>
          )}
        </div>
      </header>
      <main>{children}</main>
    </div>
  );
}
