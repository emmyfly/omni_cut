import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "OmniCut AI | Professional Video Editing Platform",
  description: "Next-generation AI-powered non-destructive video editing platform tailored for creators.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-[#090a0f] text-slate-100 antialiased selection:bg-indigo-600 selection:text-white">
        {children}
      </body>
    </html>
  );
}

