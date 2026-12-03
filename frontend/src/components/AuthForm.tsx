"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import React, { useState } from "react";
import { ApiError, apiClient } from "@/lib/api/client";
import { AlertBanner } from "./AlertBanner";

function sanitizeNextPath(raw: string | null): string {
  if (!raw) {
    return "/";
  }
  const trimmed = raw.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.includes("\\")) {
    return "/";
  }
  return trimmed;
}

export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const isRegister = mode === "register";
  const nextPath = sanitizeNextPath(searchParams.get("next"));

  async function handleSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setErrorMsg(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setErrorMsg("Please enter a valid email address.");
      return;
    }
    if (isRegister && password.length < 8) {
      setErrorMsg("Password must be at least 8 characters long.");
      return;
    }
    if (!isRegister && password.length === 0) {
      setErrorMsg("Password is required.");
      return;
    }

    setSubmitting(true);
    try {
      if (isRegister) {
        await apiClient.auth.register({ email: trimmedEmail, password });
      } else {
        await apiClient.auth.login({ email: trimmedEmail, password });
      }
      await queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
      router.replace(nextPath);
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
      } else {
        setErrorMsg("Unable to complete authentication.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-950 px-4 py-12">
      <div className="w-full max-w-md rounded-xl border border-slate-800 bg-slate-900 p-6 shadow-xl sm:p-8">
        <div className="mb-6">
          <p className="text-sm font-semibold uppercase tracking-wider text-sky-400">StoryToon</p>
          <h1 className="mt-1 text-2xl font-bold text-white">
            {isRegister ? "Create your studio account" : "Sign in to StoryToon"}
          </h1>
          <p className="mt-1 text-sm text-slate-300">
            {isRegister
              ? "Projects and custom characters stay private to your account."
              : "Turn scripts and selected characters into animated 2D MP4s."}
          </p>
        </div>

        {errorMsg ? (
          <div className="mb-4">
            <AlertBanner variant="error" message={errorMsg} />
          </div>
        ) : null}

        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <div>
            <label htmlFor="auth-email" className="block text-sm font-medium text-slate-200">
              Email address
            </label>
            <input
              id="auth-email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus-visible:outline-2 focus-visible:outline-sky-400"
              placeholder="creator@example.com"
            />
          </div>

          <div>
            <label htmlFor="auth-password" className="block text-sm font-medium text-slate-200">
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              autoComplete={isRegister ? "new-password" : "current-password"}
              required
              minLength={isRegister ? 8 : 1}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus-visible:outline-2 focus-visible:outline-sky-400"
              placeholder={isRegister ? "At least 8 characters" : "Enter your password"}
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg bg-sky-500 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 focus-visible:outline-2 focus-visible:outline-sky-300 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting
              ? isRegister
                ? "Creating account..."
                : "Signing in..."
              : isRegister
                ? "Create account"
                : "Sign in"}
          </button>
        </form>

        <p className="mt-6 text-center text-sm text-slate-300">
          {isRegister ? (
            <>
              Already have an account?{" "}
              <Link
                href="/login"
                className="font-semibold text-sky-400 hover:underline focus-visible:outline-2 focus-visible:outline-sky-400"
              >
                Sign in
              </Link>
            </>
          ) : (
            <>
              New to StoryToon?{" "}
              <Link
                href="/register"
                className="font-semibold text-sky-400 hover:underline focus-visible:outline-2 focus-visible:outline-sky-400"
              >
                Create an account
              </Link>
            </>
          )}
        </p>
      </div>
    </div>
  );
}
