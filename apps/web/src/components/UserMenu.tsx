"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { LogIn, LogOut } from "lucide-react";
import { getUserEmail, subscribeAuth } from "../lib/auth";
import { logoutUser } from "../lib/api";

/** Shows who is signed in with a sign-out button, or a sign-in link when there is no session. */
export function UserMenu() {
  const [email, setEmail] = useState<string | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const sync = () => setEmail(getUserEmail());
    sync();
    setReady(true);
    return subscribeAuth(sync);
  }, []);

  if (!ready) return null; // avoid a hydration mismatch: storage is only readable in the browser

  if (!email) {
    return (
      <Link
        href="/login"
        className="flex items-center gap-1.5 px-3 py-2 border border-slate-800 hover:border-indigo-500/50 bg-[#121522] text-slate-300 hover:text-white rounded-xl text-xs font-semibold transition-all"
      >
        <LogIn className="h-4 w-4 text-indigo-400" />
        <span>Sign in</span>
      </Link>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <span className="hidden md:inline text-[11px] text-slate-400 max-w-[160px] truncate" title={email}>
        {email}
      </span>
      <button
        onClick={() => {
          logoutUser();
          window.location.assign("/");
        }}
        className="flex items-center gap-1.5 px-3 py-2 border border-slate-800 hover:border-red-500/50 bg-[#121522] text-slate-300 hover:text-white rounded-xl text-xs font-semibold transition-all"
        title="Sign out"
      >
        <LogOut className="h-4 w-4 text-red-400" />
        <span>Sign out</span>
      </button>
    </div>
  );
}
