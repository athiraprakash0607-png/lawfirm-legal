import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Legal Workspace — Collaborative Case & Document Platform",
  description: "Firm-isolated legal document editor, review, and merge workspace",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
