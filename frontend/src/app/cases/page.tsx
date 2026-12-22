"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { apiFetch, clearAuth, getCurrentUser } from "@/lib/api";

interface CaseItem {
  id: string;
  title: string;
  description: string;
  is_restricted: boolean;
  firm_name: string;
  client_name: string;
  my_role: string;
}

export default function CasesPage() {
  const router = useRouter();
  const [cases, setCases] = useState<CaseItem[]>([]);
  const [error, setError] = useState("");
  const [inviteInput, setInviteInput] = useState("");
  const [user, setUser] = useState<{ full_name: string; email: string } | null>(null);

  useEffect(() => {
    setUser(getCurrentUser());
    apiFetch<{ cases: CaseItem[] }>("/api/cases")
      .then((d) => setCases(d.cases))
      .catch((err) => {
        setError(err.message);
        if (err.message.toLowerCase().includes("auth") || err.message.toLowerCase().includes("credential")) {
          router.push("/login");
        }
      });
  }, [router]);

  function handleOpenInvite(e: React.FormEvent) {
    e.preventDefault();
    const raw = inviteInput.trim();
    if (!raw) return;
    const token = raw.includes("/invite/") ? raw.split("/invite/").pop() || "" : raw;
    if (token) {
      router.push(`/invite/${token}`);
    }
  }

  async function handleLogout() {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch {}
    clearAuth();
    router.push("/login");
  }

  return (
    <main className="mx-auto max-w-5xl px-6 py-8">
      <header className="flex items-center justify-between border-b border-slate-200 pb-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Your Permitted Cases</h1>
          {user && (
            <p className="text-xs text-slate-500">
              Signed in as <span className="font-semibold text-slate-700">{user.full_name}</span> ({user.email})
            </p>
          )}
        </div>
        <button
          onClick={handleLogout}
          className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
        >
          Sign out
        </button>
      </header>

      {error && <div className="mt-4 rounded-lg bg-red-50 p-3 text-xs text-red-700">{error}</div>}

      <form
        onSubmit={handleOpenInvite}
        className="mt-6 flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
      >
        <span className="text-xs font-semibold text-slate-700">Have an invitation link or token?</span>
        <input
          value={inviteInput}
          onChange={(e) => setInviteInput(e.target.value)}
          placeholder="Paste http://localhost:3000/invite/... or token"
          className="min-w-[260px] flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs focus:border-slate-900 focus:outline-none"
        />
        <button
          type="submit"
          className="rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
        >
          Accept Invite
        </button>
      </form>

      <div className="mt-6 grid gap-4 sm:grid-cols-2">
        {cases.map((c) => (
          <Link
            key={c.id}
            href={`/cases/${c.id}`}
            className="block rounded-xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-slate-400"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-500">
                {c.firm_name} · {c.client_name}
              </span>
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold uppercase text-slate-700">
                {c.my_role}
              </span>
            </div>
            <h2 className="mt-2 text-lg font-semibold text-slate-900">{c.title}</h2>
            <p className="mt-1 text-xs text-slate-600">{c.description}</p>
            {c.is_restricted && (
              <span className="mt-3 inline-block rounded bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                Restricted Case
              </span>
            )}
          </Link>
        ))}
      </div>
    </main>
  );
}
