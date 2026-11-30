import { readRun } from "@/lib/storage";
export const dynamic = "force-dynamic";
export async function GET(
  _request: Request,
  { params }: { params: Promise<{ id: string[] }> },
) {
  try {
    return Response.json(await readRun((await params).id.join("/")), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return Response.json(
      { error: "Trace not found or unreadable. It may have been removed." },
      { status: 404 },
    );
  }
}
