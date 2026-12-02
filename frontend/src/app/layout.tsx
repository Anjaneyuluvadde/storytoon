import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "StoryToon",
  description: "Turn a script and characters into an animated 2D cartoon MP4.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-950 text-slate-100 antialiased">{children}</body>
    </html>
  );
}
