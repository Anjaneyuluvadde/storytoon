"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import React, { useEffect, useState } from "react";
import { ApiError, configureApiClient } from "@/lib/api/client";

export function Providers({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();

  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 10_000,
            retry: (failureCount, error) => {
              if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
                return false;
              }
              return failureCount < 1;
            },
          },
        },
      }),
  );

  useEffect(() => {
    configureApiClient({
      onUnauthorized: () => {
        if (pathname === "/login" || pathname === "/register") {
          return;
        }
        const safeNext = pathname && pathname.startsWith("/") ? pathname : "/";
        router.replace(`/login?next=${encodeURIComponent(safeNext)}`);
      },
    });
  }, [pathname, router]);

  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
