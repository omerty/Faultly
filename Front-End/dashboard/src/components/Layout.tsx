import { Sidebar } from "./Sidebar";
import { useQuery } from "@tanstack/react-query";
import { fetchRuns } from "@/lib/api";

export function Layout({ children }: { children: React.ReactNode }) {
  const { isError } = useQuery({
    queryKey: ["runs"],
    queryFn: fetchRuns,
    retry: false,
  });

  return (
    <div className="flex min-h-screen w-full bg-background text-foreground">
      <Sidebar />
      <main className="flex-1 min-w-0">
        {isError && (
          <div className="bg-failure/15 border-b border-failure/40 text-failure px-6 py-2 text-xs">
            Cannot connect to backend — make sure uvicorn is running on port 8000
          </div>
        )}
        {children}
      </main>
    </div>
  );
}
