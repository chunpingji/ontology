import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "术语工作台",
  description: "领域词库、术语发现和实体关系图谱",
};
export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
