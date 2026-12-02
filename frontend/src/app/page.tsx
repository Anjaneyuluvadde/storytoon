export default function HomePage() {
  const apiUrl = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

  return (
    <main className="mx-auto flex min-h-screen max-w-4xl flex-col items-center justify-center px-6 py-16 text-center">
      <span className="mb-4 rounded-full border border-amber-500/30 bg-amber-500/10 px-4 py-1 text-xs font-semibold uppercase tracking-widest text-amber-300">
        StoryToon Studio
      </span>
      <h1 className="text-4xl font-bold tracking-tight text-white sm:text-5xl">
        Script to 2D Cartoon MP4
      </h1>
      <p className="mt-4 max-w-xl text-base text-slate-300">
        Foundation workspace ready. Select characters, analyze scripts into fixed-asset scenes,
        generate voices, and render animated MP4 episodes.
      </p>
      <div className="mt-8 rounded-xl border border-slate-800 bg-slate-900/70 px-6 py-4 text-sm text-slate-300">
        Backend API target: <code className="text-amber-300">{apiUrl}</code>
      </div>
    </main>
  );
}
