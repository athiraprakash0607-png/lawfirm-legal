"use client";

import { use, useEffect, useRef, useState } from "react";
import Link from "next/link";
import TipTapEditor from "@/components/TipTapEditor";
import { API_BASE, apiFetch, fetchAuthorizedBlob, getToken } from "@/lib/api";

type SyncState = "saved" | "saving" | "offline" | "revoked";

export default function DocumentEditorPage({
  params,
}: {
  params: Promise<{ caseId: string; docId: string }>;
}) {
  const { caseId, docId } = use(params);
  const [editorData, setEditorData] = useState<any>(null);
  const [activeBranchId, setActiveBranchId] = useState<string>("");
  const [currentJson, setCurrentJson] = useState<any>(null);
  const [externalContent, setExternalContent] = useState<any>(null);
  const [syncState, setSyncState] = useState<SyncState>("saved");
  const [isOffline, setIsOffline] = useState(false);
  const [presence, setPresence] = useState<any[]>([]);
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [errorBanner, setErrorBanner] = useState("");
  const [changeNote, setChangeNote] = useState("");

  // Selection & Comments
  const [selectedText, setSelectedText] = useState("");
  const [activeBlockId, setActiveBlockId] = useState<string | null>(null);
  const [commentBody, setCommentBody] = useState("");
  const [rightTab, setRightTab] = useState<"comments" | "review" | "source">("comments");

  // Review Table & Source Viewer
  const [reviewRows, setReviewRows] = useState<any[]>([]);
  const [correctionInputs, setCorrectionInputs] = useState<Record<string, string>>({});
  const [citationDetail, setCitationDetail] = useState<any>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const pendingQueueRef = useRef<any[]>([]);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  async function loadEditor(branchIdParam?: string) {
    const q = branchIdParam ? `?branch_id=${encodeURIComponent(branchIdParam)}` : "";
    const data = await apiFetch<any>(`/api/documents/${docId}/editor${q}`);
    setEditorData(data);
    setActiveBranchId(data.active_branch_id);
    setCurrentJson(data.head_revision.content_json);
    setExternalContent(data.head_revision.content_json);
  }

  async function loadReviewTable(refresh = false) {
    const res = await apiFetch<{ rows: any[] }>(
      `/api/cases/${caseId}/review-table${refresh ? "?refresh=true" : ""}`
    );
    setReviewRows(res.rows);
  }

  useEffect(() => {
    loadEditor().catch((e) => setErrorBanner(e.message));
    loadReviewTable().catch(() => {});
  }, [docId]);

  // WebSocket collaboration & offline queue flush
  useEffect(() => {
    if (!activeBranchId || isOffline) {
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      if (isOffline) setSyncState("offline");
      return;
    }

    const token = getToken();
    if (!token) return;
    const wsBase = API_BASE.replace(/^http/, "ws");
    const ws = new WebSocket(
      `${wsBase}/ws/documents/${docId}/branches/${activeBranchId}?token=${encodeURIComponent(token)}`
    );
    wsRef.current = ws;

    ws.onopen = () => {
      setSyncState("saved");
      // Flush any queued offline updates with their original client_update_id
      const queue = [...pendingQueueRef.current];
      pendingQueueRef.current = [];
      for (const item of queue) {
        setSyncState("saving");
        ws.send(JSON.stringify(item));
      }
    };

    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.type === "presence") {
        setPresence(msg.users || []);
      } else if (msg.type === "ack") {
        setSyncState("saved");
      } else if (msg.type === "content_update" && msg.content_json) {
        if (typeof msg.sent_at_ms === "number") {
          setLatencyMs(Math.max(1, Date.now() - msg.sent_at_ms));
        }
        setCurrentJson(msg.content_json);
        setExternalContent(msg.content_json);
      } else if (msg.type === "error" && msg.code === 4403) {
        setSyncState("revoked");
        setErrorBanner(msg.detail || "Your case access was removed. Pending edits were NOT saved.");
      }
    };

    ws.onclose = (ev) => {
      if (ev.code === 4403) {
        setSyncState("revoked");
        setErrorBanner("Your case access was removed. Unsent edits in this tab were NOT saved.");
      }
    };

    return () => {
      ws.close();
    };
  }, [docId, activeBranchId, isOffline]);

  function handleEditorChange(json: any, sel: string, blockId: string | null) {
    setCurrentJson(json);
    setSelectedText(sel);
    setActiveBlockId(blockId);

    const updatePayload = {
      type: "content_update",
      client_update_id: crypto.randomUUID(),
      content_json: json,
      change_note: "Live collaborative edit",
      sent_at_ms: Date.now(),
    };

    if (isOffline || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
      setSyncState(syncState === "revoked" ? "revoked" : "offline");
      pendingQueueRef.current = [updatePayload];
      return;
    }

    setSyncState("saving");
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => {
      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify(updatePayload));
      }
    }, 300);
  }

  async function handleSaveRevision() {
    if (!currentJson) return;
    setSyncState("saving");
    try {
      await apiFetch(`/api/documents/${docId}/branches/${activeBranchId}/revisions`, {
        method: "POST",
        body: JSON.stringify({
          content_json: currentJson,
          change_note: changeNote.trim() || "Manual saved revision",
        }),
      });
      setChangeNote("");
      setSyncState("saved");
      await loadEditor(activeBranchId);
    } catch (err: any) {
      setSyncState("revoked");
      setErrorBanner(err.message);
    }
  }

  async function handleExportDocx() {
    const blob = await fetchAuthorizedBlob(
      `/api/documents/${docId}/export-docx?branch_id=${encodeURIComponent(activeBranchId)}`
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${editorData?.document?.title || "document"}.docx`;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleImportDocx(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    await apiFetch(
      `/api/documents/${docId}/import-docx?branch_id=${encodeURIComponent(activeBranchId)}`,
      { method: "POST", body: fd }
    );
    await loadEditor(activeBranchId);
  }

  async function handleAddComment(e: React.FormEvent) {
    e.preventDefault();
    if (!commentBody.trim()) return;
    await apiFetch(`/api/documents/${docId}/comments`, {
      method: "POST",
      body: JSON.stringify({
        branch_id: activeBranchId,
        body: commentBody,
        anchor_block_id: activeBlockId,
        anchor_quote: selectedText.slice(0, 120),
      }),
    });
    setCommentBody("");
    await loadEditor(activeBranchId);
  }

  async function handleToggleComment(commentId: string, nextStatus: "open" | "resolved") {
    await apiFetch(`/api/comments/${commentId}`, {
      method: "PATCH",
      body: JSON.stringify({ status: nextStatus }),
    });
    await loadEditor(activeBranchId);
  }

  async function handleViewCitation(citationId: string) {
    const res = await apiFetch<any>(`/api/citations/${citationId}`);
    setCitationDetail(res);
    setRightTab("source");
  }

  async function handleSaveCorrection(fieldKey: string) {
    const value = correctionInputs[fieldKey]?.trim();
    if (!value) return;
    await apiFetch(`/api/cases/${caseId}/review-table/${fieldKey}/correction`, {
      method: "POST",
      body: JSON.stringify({ value, note: "Entered from review table" }),
    });
    await loadReviewTable();
  }

  if (!editorData) {
    return (
      <main className="mx-auto max-w-5xl p-8 text-sm text-slate-600">
        {errorBanner ? (
          <div className="rounded-lg bg-red-50 p-4 text-red-700">{errorBanner}</div>
        ) : (
          "Loading document editor..."
        )}
      </main>
    );
  }

  const canEdit = editorData.my_role === "partner" || editorData.my_role === "editor";

  return (
    <main className="mx-auto max-w-7xl px-4 py-6">
      {/* Top Toolbar */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <Link href={`/cases/${caseId}`} className="text-xs text-slate-500 hover:underline">
            ← Back to Case
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-bold text-slate-900">{editorData.document.title}</h1>
            <select
              value={activeBranchId}
              onChange={(e) => loadEditor(e.target.value)}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs"
            >
              {editorData.branches.map((b: any) => (
                <option key={b.id} value={b.id}>
                  Branch: {b.name}
                </option>
              ))}
            </select>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                syncState === "saved"
                  ? "bg-emerald-100 text-emerald-800"
                  : syncState === "saving"
                  ? "bg-amber-100 text-amber-800"
                  : syncState === "offline"
                  ? "bg-orange-100 text-orange-800"
                  : "bg-red-100 text-red-800"
              }`}
            >
              {syncState === "saved" && "Saved"}
              {syncState === "saving" && "Saving..."}
              {syncState === "offline" && "Offline (unsent kept locally)"}
              {syncState === "revoked" && "Access removed — NOT saved"}
            </span>
            {latencyMs !== null && (
              <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
                Sync latency: {latencyMs} ms
              </span>
            )}
          </div>
          <p className="mt-1 text-[11px] text-slate-500">
            Online on branch:{" "}
            {presence.length > 0
              ? presence.map((u) => `${u.full_name} (${u.role})`).join(", ")
              : "Connecting..."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setIsOffline((v) => !v)}
            className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${
              isOffline
                ? "border-orange-400 bg-orange-50 text-orange-800"
                : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            {isOffline ? "Go Online (Reconnect)" : "Simulate Offline"}
          </button>

          {canEdit && (
            <>
              <label className="cursor-pointer rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-slate-50">
                Import DOCX
                <input type="file" accept=".docx" className="hidden" onChange={handleImportDocx} />
              </label>
              <input
                value={changeNote}
                onChange={(e) => setChangeNote(e.target.value)}
                placeholder="Change note..."
                className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              />
              <button
                type="button"
                onClick={handleSaveRevision}
                className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
              >
                Save Revision (v{editorData.head_revision.version_num})
              </button>
            </>
          )}
          <button
            type="button"
            onClick={handleExportDocx}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-slate-50"
          >
            Export DOCX
          </button>
        </div>
      </header>

      {errorBanner && (
        <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-xs font-medium text-red-800">
          {errorBanner}
        </div>
      )}

      <p className="mt-2 text-[11px] text-slate-500">{editorData.import_export_note}</p>

      {/* Split Layout: Editor Left + Evidence/Comments/Review Right */}
      <div className="mt-4 grid gap-6 lg:grid-cols-12">
        <section className="lg:col-span-7">
          <TipTapEditor
            initialContent={editorData.head_revision.content_json}
            externalContent={externalContent}
            editable={canEdit && syncState !== "revoked"}
            onContentChange={handleEditorChange}
            onSelectionChange={(sel, bid) => {
              setSelectedText(sel);
              setActiveBlockId(bid);
            }}
          />
        </section>

        <aside className="lg:col-span-5">
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex border-b border-slate-200 text-xs font-semibold">
              <button
                onClick={() => setRightTab("comments")}
                className={`flex-1 py-2.5 ${
                  rightTab === "comments" ? "border-b-2 border-slate-900 text-slate-900" : "text-slate-500"
                }`}
              >
                Comments ({editorData.comments.length})
              </button>
              <button
                onClick={() => {
                  setRightTab("review");
                  loadReviewTable(true);
                }}
                className={`flex-1 py-2.5 ${
                  rightTab === "review" ? "border-b-2 border-slate-900 text-slate-900" : "text-slate-500"
                }`}
              >
                Review Table
              </button>
              <button
                onClick={() => setRightTab("source")}
                className={`flex-1 py-2.5 ${
                  rightTab === "source" ? "border-b-2 border-slate-900 text-slate-900" : "text-slate-500"
                }`}
              >
                Source Viewer
              </button>
            </div>

            <div className="max-h-[560px] overflow-y-auto p-4">
              {rightTab === "comments" && (
                <div className="space-y-4">
                  <form onSubmit={handleAddComment} className="space-y-2 border-b border-slate-100 pb-3">
                    {selectedText && (
                      <p className="rounded bg-slate-50 p-2 text-[11px] italic text-slate-600">
                        Selected: &ldquo;{selectedText.slice(0, 100)}&rdquo;
                      </p>
                    )}
                    <textarea
                      rows={2}
                      value={commentBody}
                      onChange={(e) => setCommentBody(e.target.value)}
                      placeholder="Add a review comment..."
                      className="w-full rounded-lg border border-slate-300 p-2 text-xs"
                    />
                    <button className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white">
                      Add Comment
                    </button>
                  </form>

                  <div className="space-y-3">
                    {editorData.comments.map((c: any) => (
                      <div key={c.id} className="rounded-lg border border-slate-200 p-3 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                              c.anchor_status === "unresolved"
                                ? "bg-red-100 text-red-700"
                                : c.anchor_status === "moved"
                                ? "bg-amber-100 text-amber-700"
                                : "bg-slate-100 text-slate-700"
                            }`}
                          >
                            {c.anchor_status}
                          </span>
                          <button
                            onClick={() =>
                              handleToggleComment(c.id, c.status === "open" ? "resolved" : "open")
                            }
                            className="text-[11px] font-medium text-slate-700 underline"
                          >
                            {c.status === "open" ? "Resolve" : "Reopen"}
                          </button>
                        </div>
                        {c.anchor_quote && (
                          <p className="mt-1.5 text-[11px] italic text-slate-500">
                            &ldquo;{c.anchor_quote}&rdquo;
                          </p>
                        )}
                        <p className="mt-1 text-slate-900">{c.body}</p>
                        <p className="mt-1 text-[10px] text-slate-400">Status: {c.status}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {rightTab === "review" && (
                <div className="space-y-4">
                  <div className="flex justify-between items-center">
                    <p className="text-[11px] text-slate-500">Extracted from case documents:</p>
                    <button
                      onClick={() => loadReviewTable(true)}
                      className="text-[11px] font-medium text-slate-700 underline"
                    >
                      Refresh Scan
                    </button>
                  </div>
                  {reviewRows.map((row, rIdx) => (
                    <div key={`${row.field_key}-${rIdx}`} className="rounded-lg border border-slate-200 p-3 text-xs space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-slate-900">{row.field_label}</span>
                        <span className="rounded bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-800">
                          {row.review_status}
                        </span>
                      </div>
                      <ul className="space-y-1 text-[11px] text-slate-700">
                        {row.entries.map((e: any, idx: number) => (
                          <li key={idx} className="flex items-center justify-between gap-2">
                            <span>
                              <strong>{e.document_title}</strong> ({e.clause_label}): {e.value}
                            </span>
                            <button
                              onClick={() => handleViewCitation(e.citation_id)}
                              className="shrink-0 text-blue-700 underline"
                            >
                              Source ({e.source_status})
                            </button>
                          </li>
                        ))}
                        {row.entries.length === 0 && (
                          <li className="text-slate-500">No clause found — Unknown</li>
                        )}
                      </ul>
                      {row.lawyer_correction_value && (
                        <p className="rounded bg-blue-50 px-2 py-1 text-[11px] text-blue-900">
                          Lawyer correction: <strong>{row.lawyer_correction_value}</strong> (Not partner approval)
                        </p>
                      )}
                      {canEdit && (
                        <div className="flex gap-1.5 pt-1">
                          <input
                            value={correctionInputs[row.field_key] || ""}
                            onChange={(e) =>
                              setCorrectionInputs((prev) => ({
                                ...prev,
                                [row.field_key]: e.target.value,
                              }))
                            }
                            placeholder="Enter lawyer correction..."
                            className="flex-1 rounded border border-slate-300 px-2 py-1 text-[11px]"
                          />
                          <button
                            onClick={() => handleSaveCorrection(row.field_key)}
                            className="rounded bg-slate-800 px-2.5 py-1 text-[11px] text-white"
                          >
                            Save
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {rightTab === "source" && (
                <div className="space-y-3 text-xs">
                  {!citationDetail ? (
                    <p className="text-slate-500">
                      Click any &ldquo;Source&rdquo; link in the Review Table to inspect the exact pinned document version and excerpt.
                    </p>
                  ) : (
                    <>
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-slate-900">
                          {citationDetail.document_title} (v{citationDetail.file_version_num})
                        </span>
                        <span
                          className={`rounded px-2 py-0.5 text-[10px] font-semibold uppercase ${
                            citationDetail.source_status === "current"
                              ? "bg-emerald-100 text-emerald-800"
                              : "bg-amber-100 text-amber-800"
                          }`}
                        >
                          {citationDetail.source_status}
                        </span>
                      </div>
                      <div className="rounded border border-amber-300 bg-amber-50 p-2.5 text-[11px] text-slate-900">
                        <p className="font-semibold text-amber-900">{citationDetail.clause_label}:</p>
                        <p className="mt-1">{citationDetail.excerpt_text}</p>
                      </div>
                      <div className="space-y-1.5 border-t border-slate-100 pt-2 text-[11px] text-slate-600">
                        {(citationDetail.segments || []).map((s: any, i: number) => (
                          <p
                            key={i}
                            className={
                              s.text === citationDetail.excerpt_text ? "bg-yellow-100 font-medium text-slate-900 px-1" : ""
                            }
                          >
                            {s.text}
                          </p>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        </aside>
      </div>
    </main>
  );
}
