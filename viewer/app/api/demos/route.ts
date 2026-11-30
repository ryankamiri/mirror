import demos from "@/data/demos.json";
export async function GET() {
  return Response.json(demos);
}
