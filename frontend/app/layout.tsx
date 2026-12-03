import type { Metadata } from "next";
import "./style.css";

export const metadata: Metadata = { title: "Gold AI Trader", description: "Exness demo research and execution monitor" };

export default function RootLayout({children}: Readonly<{children: React.ReactNode}>) {
  return <html lang="en"><body>{children}</body></html>;
}
