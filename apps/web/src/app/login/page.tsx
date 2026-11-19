"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Film, Loader2 } from "lucide-react";
import { loginUser, registerUser } from "../../lib/api";
import { safeNextPath } from "../../lib/auth";

type Mode = "login" | "register";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNextPath(params.get("next"));

  const [mode, setMode] = useState<Mode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (mode === "register" && password.length < 8) {
      setError("Password must be at least 8 characters long.");
      return;
    }
    setBusy(true);
    try {
      if (mode === "register") {
        await registerUser(email.trim(), password, fullName.trim());
      } else {
        await loginUser(email.trim(), password);
      }
      router.replace(next);
    } catch (err: any) {
      setError(err?.message || "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const isLogin = mode === "login";
  const input =
    "w-full px-3 py-2.5 rounded-xl bg-[#0d0f18] border border-slate-800 focus:border-indigo-500 focus:outline-none text-sm text-white placeholder:text-slate-600";

  return (
    <main className="min-h-screen flex items-center justify-center p-4">
      <div className="w-full max-w-sm">
        <div className="flex items-center justify-center gap-2 mb-6">
          <Film className="h-6 w-6 text-indigo-400" />
          <span className="text-xl font-bold tracking-tight">OmniCut</span>
        </div>

        <form onSubmit={submit} className="bg-[#11131c] border border-slate-800 rounded-2xl p-6 shadow-2xl space-y-4">
          <div>
            <h1 className="text-lg font-bold text-white">{isLogin ? "Sign in" : "Create your account"}</h1>
            <p className="text-xs text-slate-400 mt-1">
              {isLogin ? "Welcome back. Pick up where you left off." : "Free to start. No card required."}
            </p>
          </div>

          {!isLogin && (
            <div className="space-y-1.5">
              <label htmlFor="full_name" className="text-xs font-semibold text-slate-300">Name (optional)</label>
              <input
                id="full_name"
                className={input}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                autoComplete="name"
                placeholder="Your name"
              />
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="email" className="text-xs font-semibold text-slate-300">Email</label>
            <input
              id="email"
              type="email"
              required
              className={input}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              placeholder="you@example.com"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="password" className="text-xs font-semibold text-slate-300">Password</label>
            <input
              id="password"
              type="password"
              required
              minLength={isLogin ? undefined : 8}
              className={input}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={isLogin ? "current-password" : "new-password"}
              placeholder={isLogin ? "Your password" : "At least 8 characters"}
            />
          </div>

          {error && (
            <p role="alert" className="text-xs text-red-300 bg-red-950/40 border border-red-500/30 rounded-lg px-3 py-2">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={busy}
            className="w-full flex items-center justify-center gap-2 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-60 text-white text-sm font-semibold transition-colors"
          >
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            {isLogin ? "Sign in" : "Create account"}
          </button>

          <p className="text-xs text-slate-400 text-center">
            {isLogin ? "New to OmniCut?" : "Already have an account?"}{" "}
            <button
              type="button"
              onClick={() => {
                setMode(isLogin ? "register" : "login");
                setError(null);
              }}
              className="text-indigo-400 hover:text-indigo-300 font-semibold"
            >
              {isLogin ? "Create an account" : "Sign in"}
            </button>
          </p>
        </form>

        <p className="text-center mt-4">
          <Link href="/" className="text-[11px] text-slate-500 hover:text-slate-300">
            Back to home
          </Link>
        </p>
      </div>
    </main>
  );
}

export default function LoginPage() {
  // useSearchParams requires a Suspense boundary for static prerendering.
  return (
    <Suspense fallback={null}>
      <LoginForm />
    </Suspense>
  );
}
