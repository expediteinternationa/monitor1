import { useEffect, useState } from "react";
import { ArrowLeft, File, Folder, Save } from "lucide-react";
import { api } from "../lib/api";

function joinPath(directory, name) {
  return `${directory === "/" ? "" : directory}/${name}`;
}

export function ContainerFiles({ container }) {
  const [path, setPath] = useState("/");
  const [pathInput, setPathInput] = useState("/");
  const [entries, setEntries] = useState([]);
  const [truncated, setTruncated] = useState(false);
  const [selectedFile, setSelectedFile] = useState("");
  const [content, setContent] = useState("");
  const [savedContent, setSavedContent] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    setEntries([]);
    setTruncated(false);
    setSelectedFile("");
    api.get(`/containers/${encodeURIComponent(container.key)}/files`, { params: { path } })
      .then(({ data }) => {
        if (!active) return;
        setEntries(Array.isArray(data.entries) ? data.entries : []);
        setTruncated(Boolean(data.truncated));
        setPathInput(path);
      })
      .catch((requestError) => {
        if (active) setError(requestError.response?.data?.detail || "Unable to list container files.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [container.key, path]);

  async function openEntry(entry) {
    if (entry.type === "directory") {
      const nextPath = joinPath(path, entry.name);
      setPath(nextPath);
      setPathInput(nextPath);
      setMessage("");
      return;
    }
    if (entry.type !== "file") return;
    const filePath = joinPath(path, entry.name);
    setSelectedFile(filePath);
    setContent("");
    setSavedContent("");
    setError("");
    setMessage("");
    setLoading(true);
    try {
      const { data } = await api.get(`/containers/${encodeURIComponent(container.key)}/file`, { params: { path: filePath } });
      setContent(data.content);
      setSavedContent(data.content);
    } catch (requestError) {
      setSelectedFile("");
      setError(requestError.response?.data?.detail || "Unable to read this file. Only small UTF-8 text files can be previewed.");
    } finally {
      setLoading(false);
    }
  }

  async function saveFile(event) {
    event.preventDefault();
    if (!selectedFile || content === savedContent) return;
    if (!window.confirm(`Save changes to ${selectedFile} inside ${container.name}?`)) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await api.put(`/containers/${encodeURIComponent(container.key)}/file`, {
        path: selectedFile,
        content,
      });
      setSavedContent(content);
      setMessage("File changes saved.");
    } catch (requestError) {
      setError(requestError.response?.data?.detail || "Unable to save this file.");
    } finally {
      setBusy(false);
    }
  }

  function navigate(event) {
    event.preventDefault();
    setSelectedFile("");
    setPath(pathInput);
    setMessage("");
  }

  const parentPath = path === "/" ? "" : path.slice(0, path.lastIndexOf("/")) || "/";
  return <section className="flex min-h-0 flex-1 flex-col p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h3 className="text-sm font-medium text-slate-200">Container files</h3>
        <p className="mt-1 text-[11px] text-slate-500">Browse directories and edit existing UTF-8 text files up to 16 KB.</p>
      </div>
      <form onSubmit={navigate} className="flex min-w-[220px] flex-1 gap-2 sm:max-w-lg">
        <input aria-label="Container directory path" value={pathInput} onChange={(event) => setPathInput(event.target.value)} className="min-w-0 flex-1 rounded-lg border border-[#303747] bg-[#080a0d] px-3 py-2 font-mono text-xs text-slate-200" />
        <button type="submit" disabled={loading} className="rounded-lg border border-[#303747] px-3 py-2 text-xs text-slate-300 disabled:opacity-50">Go</button>
      </form>
    </div>
    {error && <p role="alert" className="mt-3 text-xs text-rose-300">{error}</p>}
    {message && <p role="status" className="mt-3 text-xs text-emerald-300">{message}</p>}
    <div className="mt-4 grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(220px,0.8fr)_minmax(0,1.2fr)]">
      <div className="min-h-40 overflow-auto rounded-lg border border-[#232834] bg-[#080a0d]">
        <div className="flex items-center gap-2 border-b border-[#232834] px-3 py-2 font-mono text-[10px] text-slate-500">
          <button type="button" onClick={() => { setSelectedFile(""); setPath(parentPath); setPathInput(parentPath); }} disabled={!parentPath || loading} aria-label="Go to parent directory" className="rounded p-1 text-slate-400 hover:text-cyan-300 disabled:opacity-30"><ArrowLeft size={13} /></button>
          <span className="truncate">{path}</span>
        </div>
        {loading && <p className="px-3 py-4 text-xs text-slate-500">Loading…</p>}
        {!loading && truncated && <p role="status" className="border-b border-amber-500/20 px-3 py-2 text-[10px] text-amber-300">Partial listing shown; open a subdirectory to see more.</p>}
        {!loading && entries.map((entry) => <button key={`${entry.name}-${entry.type}`} type="button" disabled={entry.type === "symlink" || entry.type === "other"} onClick={() => openEntry(entry)} className="flex w-full items-center gap-2 border-b border-[#171b22] px-3 py-2 text-left text-xs text-slate-300 hover:bg-white/5 disabled:cursor-not-allowed disabled:opacity-40">
          {entry.type === "directory" ? <Folder size={14} className="shrink-0 text-amber-300" /> : <File size={14} className="shrink-0 text-cyan-300" />}
          <span className="min-w-0 flex-1 truncate">{entry.name}</span>
          {entry.type === "file" && <span className="shrink-0 font-mono text-[10px] text-slate-600">{entry.size} B</span>}
          {entry.type === "symlink" && <span className="shrink-0 text-[10px] text-slate-600">link</span>}
        </button>)}
        {!loading && !entries.length && !error && <p className="px-3 py-4 text-xs text-slate-500">This directory is empty.</p>}
      </div>
      <form onSubmit={saveFile} className="flex min-h-40 min-w-0 flex-col rounded-lg border border-[#232834] bg-[#080a0d]">
        <div className="flex items-center justify-between gap-3 border-b border-[#232834] px-3 py-2">
          <p className="truncate font-mono text-[10px] text-slate-500">{selectedFile || "Select a text file to preview or edit"}</p>
          <button type="submit" disabled={!selectedFile || content === savedContent || busy || loading} className="flex shrink-0 items-center gap-1.5 rounded-md bg-cyan-400 px-2.5 py-1.5 text-[11px] font-semibold text-slate-950 disabled:opacity-40"><Save size={12} />{busy ? "Saving…" : "Save"}</button>
        </div>
        <textarea value={content} onChange={(event) => setContent(event.target.value)} disabled={!selectedFile || loading} spellCheck={false} aria-label="Container file content" className="min-h-0 flex-1 resize-none bg-transparent p-3 font-mono text-xs leading-5 text-slate-300 outline-none disabled:opacity-50" />
      </form>
    </div>
  </section>;
}
