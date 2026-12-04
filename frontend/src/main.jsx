import React from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { getStoredUser, token } from "./api/client.js";
import AdminDocuments from "./pages/AdminDocuments.jsx";
import AdminFeedback from "./pages/AdminFeedback.jsx";
import Chat from "./pages/Chat.jsx";
import Login from "./pages/Login.jsx";
import "./styles.css";

function RequireAuth({ children, adminOnly = false }) {
  const t = token();
  const user = getStoredUser();
  if (!t || !user) return <Navigate to="/login" replace />;
  if (adminOnly && user.role !== "admin") return <Navigate to="/chat" replace />;
  return children;
}

createRoot(document.getElementById("root")).render(
  <BrowserRouter>
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        path="/chat"
        element={
          <RequireAuth>
            <Chat />
          </RequireAuth>
        }
      />
      <Route
        path="/admin/documents"
        element={
          <RequireAuth adminOnly>
            <AdminDocuments />
          </RequireAuth>
        }
      />
      <Route
        path="/admin/feedback"
        element={
          <RequireAuth adminOnly>
            <AdminFeedback />
          </RequireAuth>
        }
      />
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  </BrowserRouter>
);
