import demos from "@/data/demos.json";
import { traceMarkdown } from "@/lib/markdown";
import { validateTrace } from "@/lib/trace";
export async function GET(request: Request) {
  const query = new URL(request.url).searchParams;
  if (query.get("format") === "markdown") {
    const demo = demos.find((trace) => trace.id === query.get("id"));
    if (!demo) return new Response("Trace not found.", { status: 404 });
    return new Response(traceMarkdown(validateTrace(demo), query.get("reasoning") === "1"), {
      headers: {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
      },
    });
  }
  return Response.json(demos);
}
