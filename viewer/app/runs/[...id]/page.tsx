import TraceViewer from "@/components/trace-viewer";
export default async function Page({
  params,
}: {
  params: Promise<{ id: string[] }>;
}) {
  return <TraceViewer runId={(await params).id.join("/")} />;
}
