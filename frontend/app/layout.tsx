import type { Metadata } from "next";
import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";
import { AsOfProvider } from "@/lib/as-of";
import { Shell } from "@/components/shell";
import "./globals.css";

export const metadata: Metadata = { title: "MemoryMesh" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${GeistSans.variable} ${GeistMono.variable}`}>
      <body className="font-sans antialiased">
        <AsOfProvider>
          <Shell>{children}</Shell>
        </AsOfProvider>
      </body>
    </html>
  );
}
