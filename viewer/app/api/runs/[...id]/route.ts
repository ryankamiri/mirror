import { readRun, TraceNotFoundError } from "@/lib/storage";
import { traceMarkdown } from "@/lib/markdown";
export async function GET(
  request: Request,
  { params }: { params: Promise<{ id: string[] }> },
) {
  try {
    const trace = await readRun((await params).id.join("/"));
    const query = new URL(request.url).searchParams;
    if (query.get("format") === "markdown") {
      return new Response(traceMarkdown(trace, query.get("reasoning") === "1"), {
        headers: {
          "Content-Type": "text/plain; charset=utf-8",
          "Cache-Control": "no-store",
          "X-Content-Type-Options": "nosniff",
        },
      });
    }
    return Response.json(trace, {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    const missing = error instanceof TraceNotFoundError;
    return Response.json(
      { error: missing ? "Trace not found. It may have been removed." : "Trace storage is unavailable. Stored conversations have not been deleted." },
      { status: missing ? 404 : 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
