import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = {
  title: "Mirror · Trace viewer",
  description: "Conversations between models, with reasoning a click away.",
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
