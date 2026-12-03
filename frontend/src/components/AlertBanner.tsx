import React from "react";

export interface AlertBannerProps {
  variant: "error" | "warning" | "success" | "info";
  title?: string;
  message: string;
  actionLabel?: string;
  onAction?: () => void;
}

const STYLES: Record<AlertBannerProps["variant"], string> = {
  error: "border-rose-500/60 bg-rose-950/60 text-rose-100",
  warning: "border-amber-500/60 bg-amber-950/60 text-amber-100",
  success: "border-emerald-500/60 bg-emerald-950/60 text-emerald-100",
  info: "border-sky-500/60 bg-sky-950/60 text-sky-100",
};

export function AlertBanner({ variant, title, message, actionLabel, onAction }: AlertBannerProps) {
  return (
    <div
      role={variant === "error" ? "alert" : "status"}
      className={`flex flex-wrap items-center justify-between gap-3 rounded-lg border px-4 py-3 text-sm ${STYLES[variant]}`}
    >
      <div>
        {title ? <p className="font-semibold">{title}</p> : null}
        <p className="text-pretty">{message}</p>
      </div>
      {actionLabel && onAction ? (
        <button
          type="button"
          onClick={onAction}
          className="rounded-md border border-current/30 bg-slate-950/40 px-3 py-1.5 text-xs font-semibold hover:bg-slate-900 focus-visible:outline-2 focus-visible:outline-sky-400"
        >
          {actionLabel}
        </button>
      ) : null}
    </div>
  );
}
