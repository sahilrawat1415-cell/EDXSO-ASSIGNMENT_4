import type { Metadata } from "next";
import { DM_Sans, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const dmSans = DM_Sans({
  subsets: ["latin"],
  weight: ["400", "700"],
  variable: "--font-body",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["400"],
  variable: "--font-code",
});

export const metadata: Metadata = {
  title: "EDXSO — LinkedIn School Influencer Discovery",
  description:
    "Editorial AI workflow to discover K-12 LinkedIn posts, extract deduplicated commenters, and rank school-ecosystem influencers.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${dmSans.variable} ${jetbrainsMono.variable}`}>
      <head>
        <link
          rel="stylesheet"
          href="https://api.fontshare.com/v2/css?f[]=general-sans@700&display=swap"
        />
      </head>
      <body>{children}</body>
    </html>
  );
}
