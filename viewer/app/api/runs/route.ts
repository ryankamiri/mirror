import { listRuns } from "@/lib/storage";
export const dynamic = "force-dynamic";
export async function GET() {
  try {
    return Response.json(await listRuns(), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return Response.json(
      {
        error:
          "Trace storage unavailable. Check the server storage configuration.",
      },
      { status: 503 },
    );
  }
}
