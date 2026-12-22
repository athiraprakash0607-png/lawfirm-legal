"use client";

import { use, useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch, fetchAuthorizedBlob } from "@/lib/api";

export default function CaseWorkspacePage({ params }: { params: Promise<{ caseId: string }> }) {
  const { caseId } = use(params);
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState("");
  const [searchQ, setSearchQ] = useState("");
  const [searchResults, setSearchResults] = useState<any[] | null>(null);
  const [folderName, setFolderName] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("reviewer");
  const [inviteLink, setInviteLink] = useState("");
  const [previewInfo, setPreviewInfo] = useState<{
    title: string;
    url?: string;
    mime: string;
    textLines?: string[];
  } | null>(null);

  async function loadCase() {
    setError("");
    try {
      const res = await apiFetch(`/api/cases/${caseId}`);
      setData(res);
    } catch (err: any) {
      setError(err.message);
    }
  }

  useEffect(() => {
    loadCase();
  }, [caseId]);

  async function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    if (!searchQ.trim()) {
      setSearchResults(null);
      return;
    }
    const res = await apiFetch<{ results: any[] }>(
      `/api/cases/${caseId}/search?q=${encodeURIComponent(searchQ)}`
    );
    setSearchResults(res.results);
  }

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("title", file.name);
    await apiFetch(`/api/cases/${caseId}/documents/upload`, { method: "POST", body: fd });
    await loadCase();
  }

  async function handleCreateFolder(e: React.FormEvent) {
    e.preventDefault();
    if (!folderName.trim()) return;
    await apiFetch(`/api/cases/${caseId}/folders`, {
      method: "POST",
      body: JSON.stringify({ name: folderName }),
    });
    setFolderName("");
    await loadCase();
  }

  async function handleInvite(e: React.FormEvent) {
    e.preventDefault();
    const res = await apiFetch(`/api/cases/${caseId}/invitations`, {
      method: "POST",
      body: JSON.stringify({ email: inviteEmail, role: inviteRole }),
    });
    setInviteLink(`${window.location.origin}/invite/${res.invite_token}`);
    setInviteEmail("");
  }

  async function handleMemberAction(userId: string, body: { role?: string; remove?: boolean }) {
    await apiFetch(`/api/cases/${caseId}/members/${userId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    await loadCase();
  }

  async function handlePreview(doc: any) {
    if (previewInfo?.url) {
      URL.revokeObjectURL(previewInfo.url);
    }
    if (doc.doc_kind === "source_pdf") {
      const blob = await fetchAuthorizedBlob(`/api/documents/${doc.id}/preview`);
      const pdfBlob = new Blob([blob], { type: "application/pdf" });
      const url = URL.createObjectURL(pdfBlob);
      setPreviewInfo({ title: doc.title, url, mime: "application/pdf" });
      return;
    }
    // For DOCX/editable files, load structured paragraphs from the editor endpoint for clean inline preview
    const ed = await apiFetch<any>(`/api/documents/${doc.id}/editor`);
    const lines: string[] = [];
    for (const node of ed.head_revision?.content_json?.content || []) {
      const collect = (n: any): string =>
        n.type === "text" ? n.text || "" : (n.content || []).map(collect).join("");
      const txt = collect(node).trim();
      if (txt) lines.push(txt);
    }
    setPreviewInfo({ title: doc.title, mime: "text/docx-preview", textLines: lines });
  }

  async function handleDownload(doc: any) {
    const blob = await fetchAuthorizedBlob(`/api/documents/${doc.id}/download`);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = doc.title;
    a.click();
    URL.revokeObjectURL(url);
  }

  if (error) {
    return (
      <main className="mx-auto max-w-4xl px-6 py-10">
        <div className="rounded-xl border border-red-200 bg-red-50 p-6 text-sm text-red-700">
          {error}
        </div>
        <Link href="/cases" className="mt-4 inline-block text-xs font-medium text-slate-700 underline">
          ← Back to permitted cases
        </Link>
      </main>
    );
  }

  if (!data) {
    return <main className="p-8 text-sm text-slate-500">Loading case workspace...</main>;
  }

  const isPartner = data.case.my_role === "partner";
  const canEdit = isPartner || data.case.my_role === "editor";

  return (
    <main className="mx-auto max-w-6xl px-6 py-8">
      <div className="flex items-center justify-between border-b border-slate-200 pb-4">
        <div>
          <Link href="/cases" className="text-xs text-slate-500 hover:underline">
            ← All Cases
          </Link>
          <h1 className="mt-1 text-2xl font-bold text-slate-900">{data.case.title}</h1>
          <p className="text-xs text-slate-500">
            {data.case.firm_name} · Client: {data.case.client_name} · Your role:{" "}
            <span className="font-semibold uppercase text-slate-800">{data.case.my_role}</span>
          </p>
        </div>

        <form onSubmit={handleSearch} className="flex gap-2">
          <input
            value={searchQ}
            onChange={(e) => setSearchQ(e.target.value)}
            placeholder="Case-scoped search..."
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
          />
          <button className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white">
            Search
          </button>
        </form>
      </div>

      {searchResults !== null && (
        <section className="mt-4 rounded-lg border border-slate-200 bg-white p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase text-slate-600">
              Search Results ({searchResults.length})
            </h2>
            <button onClick={() => setSearchResults(null)} className="text-xs text-slate-500 underline">
              Clear
            </button>
          </div>
          {searchResults.length === 0 ? (
            <p className="mt-2 text-xs text-slate-500">No matches inside this case.</p>
          ) : (
            <ul className="mt-2 space-y-1 text-xs">
              {searchResults.map((r) => (
                <li key={r.document_id}>
                  <span className="font-medium text-slate-800">{r.title}</span>{" "}
                  <span className="text-slate-500">({r.matched_in.join(", ")})</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-3">
        {/* Documents & Folders */}
        <section className="space-y-4 lg:col-span-2">
          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900">Case Documents &amp; Folders</h2>
              {canEdit && (
                <label className="cursor-pointer rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800">
                  Upload File
                  <input type="file" accept=".docx,.pdf,.txt" className="hidden" onChange={handleUpload} />
                </label>
              )}
            </div>

            {canEdit && (
              <form onSubmit={handleCreateFolder} className="mt-3 flex gap-2">
                <input
                  value={folderName}
                  onChange={(e) => setFolderName(e.target.value)}
                  placeholder="New folder name..."
                  className="rounded border border-slate-300 px-2.5 py-1 text-xs"
                />
                <button className="rounded border border-slate-300 px-2.5 py-1 text-xs hover:bg-slate-50">
                  Add Folder
                </button>
              </form>
            )}

            {data.folders.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-2">
                {data.folders.map((f: any) => (
                  <span key={f.id} className="rounded bg-slate-100 px-2.5 py-1 text-xs text-slate-700">
                    📁 {f.name}
                  </span>
                ))}
              </div>
            )}

            <div className="mt-4 divide-y divide-slate-100">
              {data.documents.map((doc: any) => (
                <div key={doc.id} className="flex items-center justify-between py-2.5 text-xs">
                  <div>
                    <p className="font-medium text-slate-900">{doc.title}</p>
                    <p className="text-[11px] text-slate-500">
                      {doc.doc_kind} · v{doc.latest_version}
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <Link
                      href={`/cases/${caseId}/documents/${doc.id}`}
                      className="rounded bg-slate-900 px-2.5 py-1 text-white hover:bg-slate-800"
                    >
                      Open Editor
                    </Link>
                    <button
                      onClick={() => handlePreview(doc)}
                      className="rounded border border-slate-300 px-2.5 py-1 hover:bg-slate-50"
                    >
                      Preview
                    </button>
                    <button
                      onClick={() => handleDownload(doc)}
                      className="rounded border border-slate-300 px-2.5 py-1 hover:bg-slate-50"
                    >
                      Download
                    </button>
                  </div>
                </div>
              ))}
              {data.documents.length === 0 && (
                <p className="py-4 text-xs text-slate-500">No documents uploaded yet.</p>
              )}
            </div>
          </div>

          {previewInfo && (
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="flex items-center justify-between pb-2">
                <span className="text-xs font-semibold text-slate-800">Preview: {previewInfo.title}</span>
                <button
                  onClick={() => {
                    if (previewInfo.url) URL.revokeObjectURL(previewInfo.url);
                    setPreviewInfo(null);
                  }}
                  className="text-xs text-slate-500 underline"
                >
                  Close
                </button>
              </div>
              {previewInfo.mime === "application/pdf" && previewInfo.url ? (
                <iframe src={previewInfo.url} className="h-[520px] w-full rounded border border-slate-200" />
              ) : (
                <div className="max-h-[420px] space-y-2 overflow-y-auto rounded border border-slate-200 bg-slate-50 p-4 text-xs leading-relaxed text-slate-800">
                  {(previewInfo.textLines || []).map((line, i) => (
                    <p key={i}>{line}</p>
                  ))}
                  {(previewInfo.textLines || []).length === 0 && (
                    <p className="text-slate-500">Document is empty.</p>
                  )}
                </div>
              )}
            </div>
          )}
        </section>

        {/* Team & Activity */}
        <aside className="space-y-4">
          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <h2 className="text-sm font-semibold text-slate-900">Team Members</h2>
            <ul className="mt-3 space-y-2.5 text-xs">
              {data.members.map((m: any) => (
                <li key={m.user_id} className="flex items-center justify-between gap-2">
                  <div>
                    <p className="font-medium text-slate-800">{m.full_name}</p>
                    <p className="text-[11px] text-slate-500">{m.role}</p>
                  </div>
                  {isPartner && (
                    <div className="flex gap-1">
                      <select
                        value={m.role}
                        onChange={(e) => handleMemberAction(m.user_id, { role: e.target.value })}
                        className="rounded border border-slate-300 px-1.5 py-0.5 text-[11px]"
                      >
                        <option value="partner">partner</option>
                        <option value="editor">editor</option>
                        <option value="reviewer">reviewer</option>
                      </select>
                      <button
                        onClick={() => handleMemberAction(m.user_id, { remove: true })}
                        className="rounded border border-red-200 px-2 py-0.5 text-[11px] text-red-700 hover:bg-red-50"
                      >
                        Remove
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>

            {isPartner && (
              <form onSubmit={handleInvite} className="mt-4 space-y-2 border-t border-slate-100 pt-3">
                <p className="text-[11px] font-semibold text-slate-700">Create One-Time Invite</p>
                <input
                  type="email"
                  required
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  placeholder="lawyer@firm.legal"
                  className="w-full rounded border border-slate-300 px-2.5 py-1 text-xs"
                />
                <div className="flex gap-2">
                  <select
                    value={inviteRole}
                    onChange={(e) => setInviteRole(e.target.value)}
                    className="rounded border border-slate-300 px-2 py-1 text-xs"
                  >
                    <option value="reviewer">reviewer</option>
                    <option value="editor">editor</option>
                    <option value="partner">partner</option>
                  </select>
                  <button className="rounded bg-slate-900 px-3 py-1 text-xs text-white">Invite</button>
                </div>
                {inviteLink && (
                  <p className="break-all rounded bg-slate-50 p-2 text-[10px] text-slate-700">
                    One-time link: {inviteLink}
                  </p>
                )}
              </form>
            )}
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <h2 className="text-sm font-semibold text-slate-900">Recent Activity</h2>
            <ul className="mt-3 space-y-2 text-[11px] text-slate-600">
              {data.recent_activity.map((a: any) => (
                <li key={a.id} className="border-b border-slate-50 pb-1">
                  <span className="font-medium text-slate-800">{a.action}</span> · {a.resource_type}
                </li>
              ))}
            </ul>
          </div>
        </aside>
      </div>
    </main>
  );
}
