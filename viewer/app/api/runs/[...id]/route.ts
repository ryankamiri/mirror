import { readRun } from "@/lib/storage";
import { traceMarkdown } from "@/lib/markdown";
export const dynamic = "force-dynamic";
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
  } catch {
    return Response.json(
      { error: "Trace not found or unreadable. It may have been removed." },
      { status: 404 },
    );
  }
}
