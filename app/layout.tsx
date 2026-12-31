import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AISE — Local software studio",
  description: "Turn requirements into a locally generated, reviewable software project.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
