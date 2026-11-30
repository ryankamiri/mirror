import Link from "next/link";
export default function NotFound() {
  return (
    <main id="empty">
      <h1>Page not found</h1>
      <p>This link does not point to a Mirror trace.</p>
      <Link href="/">Back to conversations</Link>
    </main>
  );
}
