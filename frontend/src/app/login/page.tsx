import React, { Suspense } from "react";
import { AuthForm } from "@/components/AuthForm";

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-slate-950 text-sm text-slate-300">
          Loading sign-in form...
        </div>
      }
    >
      <AuthForm mode="login" />
    </Suspense>
  );
}
