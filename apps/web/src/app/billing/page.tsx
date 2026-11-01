"use client";

import React, { useEffect, useState, Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  ArrowLeft,
  Check,
  CreditCard,
  Sparkles,
  ShieldCheck,
  CheckCircle2,
  AlertCircle,
  Clock,
  Layers,
  Crown
} from "lucide-react";

import {
  fetchPricingPlans,
  initializePayment,
  verifyPayment,
  fetchUserTransactions,
  PricingPlan,
  VerifyPaymentResponse
} from "../../lib/api";

function BillingContent() {
  const searchParams = useSearchParams();
  const [plans, setPlans] = useState<PricingPlan[]>([]);
  const [currency, setCurrency] = useState<"NGN" | "USD">("NGN");
  const [provider, setProvider] = useState<"paystack" | "flutterwave">("paystack");
  const [selectedPlan, setSelectedPlan] = useState<string>("creator_pro");
  const [isLoading, setIsLoading] = useState(false);
  const [verificationResult, setVerificationResult] = useState<VerifyPaymentResponse | null>(null);
  const [verificationError, setVerificationError] = useState<string | null>(null);
  const [transactions, setTransactions] = useState<any[]>([]);

  // Check URL params for gateway redirect return
  useEffect(() => {
    const reference = searchParams.get("reference") || searchParams.get("tx_ref");
    if (reference) {
      setIsLoading(true);
      verifyPayment(reference)
        .then((res) => {
          setVerificationResult(res);
        })
        .catch((err) => {
          setVerificationError(err.message || "Payment verification failed");
        })
        .finally(() => {
          setIsLoading(false);
        });
    }
  }, [searchParams]);

  // Load plans & user transactions
  useEffect(() => {
    fetchPricingPlans()
      .then(setPlans)
      .catch(() => {});

    fetchUserTransactions()
      .then(setTransactions)
      .catch(() => {});
  }, []);

  const handleSubscribe = async (tierId: string) => {
    setIsLoading(true);
    setVerificationError(null);
    try {
      const res = await initializePayment({
        plan_tier: tierId,
        currency,
        provider,
      });

      if (res.checkout_url) {
        window.location.href = res.checkout_url;
      }
    } catch (err: any) {
      setVerificationError(err.message || "Failed to initialize payment");
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#08090d] text-slate-100 flex flex-col selection:bg-indigo-500 selection:text-white">
      {/* Top Navbar */}
      <header className="h-16 border-b border-[#1c1f2e] bg-[#0d0f17]/80 backdrop-blur-md px-6 flex items-center justify-between sticky top-0 z-30">
        <div className="flex items-center gap-3">
          <Link
            href="/"
            className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
          >
            <ArrowLeft className="h-4 w-4" />
          </Link>
          <div className="flex items-center gap-2">
            <div className="h-7 w-7 rounded-lg bg-indigo-600 flex items-center justify-center text-white font-bold text-xs">
              <Crown className="h-4 w-4" />
            </div>
            <h1 className="font-bold text-sm text-white tracking-tight">
              OmniCut Studio Plans & Billing
            </h1>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <Link
            href="/studio"
            className="flex items-center gap-1.5 px-3 py-1.5 border border-indigo-500/30 hover:border-indigo-400 bg-indigo-950/30 text-indigo-300 hover:text-white rounded-xl text-xs font-semibold transition-all"
          >
            <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
            <span>AI Studio</span>
          </Link>

          {/* Currency Switcher (NGN / USD) */}
          <div className="flex items-center gap-2 p-1 bg-[#131622] border border-[#202538] rounded-xl text-xs font-bold">
          <button
            onClick={() => setCurrency("NGN")}
            className={`px-3 py-1.5 rounded-lg transition-all ${
              currency === "NGN"
                ? "bg-indigo-600 text-white shadow"
                : "text-slate-400 hover:text-white"
            }`}
          >
            ₦ NGN (Nigeria)
          </button>
          <button
            onClick={() => setCurrency("USD")}
            className={`px-3 py-1.5 rounded-lg transition-all ${
              currency === "USD"
                ? "bg-indigo-600 text-white shadow"
                : "text-slate-400 hover:text-white"
            }`}
          >
            $ USD (Global)
          </button>
        </div>
      </div>
    </header>

      {/* Main Content */}
      <main className="flex-1 max-w-5xl w-full mx-auto p-6 md:p-10 space-y-10">
        {/* Verification Success Banner */}
        {verificationResult && (
          <div className="p-4 rounded-2xl bg-emerald-950/40 border border-emerald-500/40 flex items-center gap-3 animate-in fade-in">
            <CheckCircle2 className="h-6 w-6 text-emerald-400 shrink-0" />
            <div className="flex-1">
              <h3 className="font-bold text-sm text-white">Payment Verified Successfully</h3>
              <p className="text-xs text-emerald-300">
                {verificationResult.message} Your account is now active on{" "}
                <span className="font-mono font-bold uppercase">{verificationResult.user_tier}</span>.
              </p>
            </div>
            <Link
              href="/"
              className="px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold transition-all shadow"
            >
              Start Editing
            </Link>
          </div>
        )}

        {/* Verification Error Banner */}
        {verificationError && (
          <div className="p-4 rounded-2xl bg-rose-950/40 border border-rose-500/40 flex items-center gap-3 animate-in fade-in">
            <AlertCircle className="h-6 w-6 text-rose-400 shrink-0" />
            <div className="flex-1">
              <h3 className="font-bold text-sm text-white">Payment Notice</h3>
              <p className="text-xs text-rose-300">{verificationError}</p>
            </div>
          </div>
        )}

        {/* Hero Header */}
        <div className="text-center space-y-3 max-w-xl mx-auto">
          <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-indigo-950/60 border border-indigo-500/30 text-indigo-400 text-xs font-semibold">
            <Sparkles className="h-3.5 w-3.5" />
            <span>Built for Nigerian Creators & Studios</span>
          </div>
          <h2 className="text-2xl md:text-3xl font-extrabold text-white tracking-tight">
            Flexible local payments. Unlocked AI capabilities.
          </h2>
          <p className="text-xs md:text-sm text-slate-400">
            Pay directly via Naira Cards, Bank Transfer, USSD, or OPay via Paystack and Flutterwave.
          </p>
        </div>

        {/* Payment Provider Toggle */}
        <div className="flex items-center justify-center gap-3 text-xs">
          <span className="text-slate-400 font-semibold">Gateway:</span>
          <div className="inline-flex p-1 bg-[#121522] border border-[#202538] rounded-xl font-bold">
            <button
              onClick={() => setProvider("paystack")}
              className={`px-3 py-1.5 rounded-lg transition-all ${
                provider === "paystack"
                  ? "bg-[#09a5db]/20 border border-[#09a5db] text-[#09a5db]"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              Paystack (Recommended)
            </button>
            <button
              onClick={() => setProvider("flutterwave")}
              className={`px-3 py-1.5 rounded-lg transition-all ${
                provider === "flutterwave"
                  ? "bg-[#fb9129]/20 border border-[#fb9129] text-[#fb9129]"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              Flutterwave
            </button>
          </div>
        </div>

        {/* Pricing Cards Grid */}
        <div className="grid md:grid-cols-2 gap-6 max-w-4xl mx-auto">
          {plans.map((plan) => {
            const isSelected = selectedPlan === plan.tier_id;
            const price = currency === "NGN" ? `₦${plan.price_ngn.toLocaleString()}` : `$${plan.price_usd}`;

            return (
              <div
                key={plan.tier_id}
                onClick={() => setSelectedPlan(plan.tier_id)}
                className={`p-6 rounded-2xl border transition-all cursor-pointer relative flex flex-col justify-between ${
                  isSelected
                    ? "bg-[#111422] border-indigo-500 ring-2 ring-indigo-500/30 shadow-2xl shadow-indigo-600/20"
                    : "bg-[#0e1019] border-slate-800 hover:border-slate-700"
                }`}
              >
                {plan.tier_id === "creator_pro" && (
                  <span className="absolute -top-3 right-6 px-3 py-0.5 rounded-full bg-gradient-to-r from-indigo-500 to-purple-600 text-white font-bold text-[10px] uppercase tracking-wider shadow">
                    Most Popular
                  </span>
                )}

                <div className="space-y-4">
                  <div>
                    <h3 className="font-bold text-lg text-white">{plan.name}</h3>
                    <div className="mt-2 flex items-baseline gap-1">
                      <span className="text-3xl font-extrabold text-white">{price}</span>
                      <span className="text-xs text-slate-400">/{plan.billing_cycle}</span>
                    </div>
                  </div>

                  <ul className="space-y-2.5 pt-2 border-t border-slate-800/80">
                    {plan.features.map((feat, idx) => (
                      <li key={idx} className="flex items-start gap-2 text-xs text-slate-300">
                        <Check className="h-4 w-4 text-emerald-400 shrink-0 mt-0.5" />
                        <span>{feat}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="pt-6 mt-6 border-t border-slate-800/80">
                  <button
                    onClick={() => handleSubscribe(plan.tier_id)}
                    disabled={isLoading}
                    className={`w-full py-3 rounded-xl text-xs font-bold shadow-lg transition-all flex items-center justify-center gap-2 ${
                      isSelected
                        ? "bg-indigo-600 hover:bg-indigo-500 text-white shadow-indigo-600/30"
                        : "bg-slate-800 hover:bg-slate-700 text-white"
                    }`}
                  >
                    <CreditCard className="h-4 w-4" />
                    <span>
                      {isLoading ? "Redirecting to Gateway..." : `Subscribe with ${provider === "paystack" ? "Paystack" : "Flutterwave"}`}
                    </span>
                  </button>
                </div>
              </div>
            );
          })}
        </div>

        {/* Payment History / Transactions */}
        {transactions.length > 0 && (
          <div className="space-y-3 pt-6 border-t border-slate-800">
            <h3 className="font-bold text-sm text-slate-300">Transaction History</h3>
            <div className="border border-slate-800 rounded-xl overflow-hidden bg-[#0e1019]">
              <table className="w-full text-xs text-left">
                <thead className="bg-[#121522] text-slate-400 font-semibold border-b border-slate-800">
                  <tr>
                    <th className="p-3">Reference</th>
                    <th className="p-3">Plan</th>
                    <th className="p-3">Amount</th>
                    <th className="p-3">Provider</th>
                    <th className="p-3">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {transactions.map((tx) => (
                    <tr key={tx.id} className="text-slate-300">
                      <td className="p-3 font-mono text-slate-400">{tx.reference}</td>
                      <td className="p-3 uppercase font-semibold">{tx.plan_tier}</td>
                      <td className="p-3 font-bold">{tx.currency} {tx.amount.toLocaleString()}</td>
                      <td className="p-3 uppercase text-indigo-400">{tx.provider}</td>
                      <td className="p-3">
                        <span className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase ${
                          tx.status === "success"
                            ? "bg-emerald-950 text-emerald-400 border border-emerald-500/30"
                            : "bg-amber-950 text-amber-400 border border-amber-500/30"
                        }`}>
                          {tx.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

export default function BillingPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen bg-[#08090d] flex items-center justify-center text-slate-400 gap-3">
          <div className="h-6 w-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
          <span className="text-sm">Loading billing plans...</span>
        </div>
      }
    >
      <BillingContent />
    </Suspense>
  );
}
