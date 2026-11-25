import type { Metadata } from "next";
import { AuthProvider } from "@/lib/auth";
import "./globals.css";

export const metadata: Metadata = {
  title: "LLMWatch — Cost & Latency Intelligence",
  description: "Monitor, analyze and optimize the cost, latency and reliability of LLM applications.",
};

const themeScript = `try{var t=localStorage.getItem('llmwatch.theme');if(t!=='light')document.documentElement.classList.add('dark')}catch(e){document.documentElement.classList.add('dark')}`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: themeScript }} /></head>
      <body><AuthProvider>{children}</AuthProvider></body>
    </html>
  );
}
