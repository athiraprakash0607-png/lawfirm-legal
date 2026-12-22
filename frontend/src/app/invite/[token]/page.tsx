"use client";

import { use, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { apiFetch, setAuth } from "@/lib/api";

export default function AcceptInvitePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const router = useRouter();
  const [info, setInfo] = useState<{
    email: string;
    role: string;
    case_title: string;
    user_exists: boolean;
    existing_name: string | null;
  } | null>(null);
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    apiFetch<any>(`/api/auth/invitations/${token}`)
      .then(setInfo)
      .catch((err) => setError(err.message));
  }, [token]);

  async function handleAccept(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    try {
      const body = info?.user_exists ? {} : { full_name: fullName, password };
      const res = await apiFetch(`/api/auth/invitations/${token}/accept`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      setAuth(res.access_token, res.user);
      router.push(`/cases/${res.case_id}`);
    } catch (err: any) {
      setError(err.message);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6">
      <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-lg font-bold text-slate-900">Accept Case Invitation</h1>
        {info ? (
          <p className="mt-1 text-xs text-slate-600">
            Case: <span className="font-semibold">{info.case_title}</span> · Role:{" "}
            <span className="font-semibold uppercase">{info.role}</span> · Email:{" "}
            <span className="font-semibold">{info.email}</span>
          </p>
        ) : (
          <p className="mt-1 text-xs text-slate-500">One-time expiring invitation link.</p>
        )}

        <form onSubmit={handleAccept} className="mt-4 space-y-3">
          {info && !info.user_exists && (
            <>
              <input
                required
                placeholder="Your full name"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
              <input
                required
                type="password"
                placeholder="Set password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </>
          )}
          {info?.user_exists && (
            <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-700">
              Existing account detected ({info.existing_name}). Click below to join this case immediately.
            </p>
          )}
          {error && <p className="text-xs text-red-600">{error}</p>}
          <button
            disabled={!info}
            className="w-full rounded-lg bg-slate-900 py-2 text-sm font-medium text-white disabled:opacity-50"
          >
            Accept &amp; Open Case
          </button>
        </form>
      </div>
    </main>
  );
}
