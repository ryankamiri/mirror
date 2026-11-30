import { listRuns } from "@/lib/storage";
export async function GET() {
  try {
    return Response.json(await listRuns(), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return Response.json(
      {
        error:
          "Trace storage is temporarily unavailable. Your saved conversations have not been deleted.",
      },
      { status: 503 },
    );
  }
}
