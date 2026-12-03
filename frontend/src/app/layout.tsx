import type { Metadata } from "next";
import { Providers } from "@/components/Providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "StoryToon — 2D Animated Story Studio",
  description: "Turn a script and characters into an animated 2D cartoon MP4.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="font-devanagari min-h-screen bg-slate-950 text-slate-100 antialiased selection:bg-sky-500/30">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
