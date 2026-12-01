import axios from "axios";
import { useEffect, useState, useCallback } from "react";

export const BACKEND_URL = process.env.REACT_APP_BACKEND_URL || "";
export const api = axios.create({ baseURL: BACKEND_URL ? `${BACKEND_URL}/api` : "/api" });

export function usePoll(path, interval = 5000, params) {
  const [data, setData] = useState(null);
  const key = JSON.stringify(params || {});
  const load = useCallback(async () => {
    try {
      const r = await api.get(path, { params: JSON.parse(key) });
      setData(r.data);
    } catch (e) {
      console.error(path, e);
    }
  }, [path, key]);
  useEffect(() => {
    load();
    const t = setInterval(load, interval);
    return () => clearInterval(t);
  }, [load, interval]);
  return [data, load];
}

export const fmtBytes = (b) => {
  if (!b) return "0 B";
  const u = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(Math.floor(Math.log(b) / Math.log(1024)), 4);
  return `${(b / 1024 ** i).toFixed(i ? 1 : 0)} ${u[i]}`;
};

export const fmtRate = (b) => `${fmtBytes(b)}/s`;

export const fmtTime = (iso) =>
  iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";

export const fmtDuration = (iso) => {
  if (!iso) return "-";
  const s = Math.max(Math.floor((Date.now() - new Date(iso)) / 1000), 0);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
};

export const slug = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "-");
