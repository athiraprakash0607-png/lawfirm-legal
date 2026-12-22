import Link from "next/link";

export default function HomePage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col items-center justify-center px-6 text-center">
      <span className="rounded-full bg-slate-200 px-3 py-1 text-xs font-semibold uppercase tracking-wide text-slate-700">
        Legal Workspace Prototype
      </span>
      <h1 className="mt-4 text-3xl font-bold tracking-tight text-slate-900">
        Collaborative Legal Case &amp; Document Workspace
      </h1>
      <p className="mt-3 text-sm text-slate-600">
        Firm-isolated cases, evidence-linked editing, real-time collaboration,
        Git-style branch approvals, and demo-mode AI suggestions.
      </p>
      <div className="mt-6 flex gap-3">
        <Link
          href="/login"
          className="rounded-lg bg-slate-900 px-5 py-2.5 text-sm font-medium text-white hover:bg-slate-800"
        >
          Sign in to Workspace
        </Link>
      </div>
    </main>
  );
}
