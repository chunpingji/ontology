"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import type { Paged } from "@/lib/api";

const labels: Record<string, string> = {
  queued: "排队中",
  running: "处理中",
  complete: "已完成",
  failed: "失败",
  pending: "待审校",
  hold: "保留待核",
  draft: "已收录草稿",
  published: "已发布",
  correction: "有更正草稿",
  excluded: "已排除",
};
export function Status({ value }: { value: string }) {
  return (
    <Badge variant="secondary" className={"status status-" + value}>
      {labels[value] || value}
    </Badge>
  );
}
export function Feedback({
  error,
  text = "正在加载…",
}: {
  error?: string;
  text?: string;
}) {
  return (
    <p
      className={error ? "feedback error" : "feedback"}
      role={error ? "alert" : "status"}
    >
      {error || text}
    </p>
  );
}
export function SearchBox({
  value,
  onChange,
  hint,
}: {
  value: string;
  onChange: (s: string) => void;
  hint: string;
}) {
  return (
    <label className="search">
      <Search size={16} />
      <Input
        aria-label={hint}
        type="search"
        placeholder={hint}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}
export function usePages(initial = 5) {
  const [page, setPage] = useState(1),
    [size, setSize] = useState(initial);
  return {
    page,
    size,
    setPage,
    setSize: (n: number) => {
      setSize(n);
      setPage(1);
    },
    reset: () => setPage(1),
  };
}
export type Pages = ReturnType<typeof usePages>;
export function Pager({
  data,
  pages,
  label,
}: {
  data: Pick<Paged<unknown>, "page" | "total" | "page_size">;
  pages: Pages;
  label: string;
}) {
  const { total, page, page_size } = data;
  if (!total) return null;
  const count = Math.ceil(total / page_size),
    start = (page - 1) * page_size + 1,
    end = Math.min(total, page * page_size);
  return (
    <nav className="pager" aria-label={label}>
      <span aria-live="polite">
        第 {start === end ? start : start + "–" + end} 条，共 {total} 条
      </span>
      <div>
        <select
          aria-label="每页条数"
          value={pages.size}
          onChange={(e) => pages.setSize(+e.target.value)}
        >
          {[3, 5, 10, 20, 50].map((n) => (
            <option key={n} value={n}>
              {n} 条 / 页
            </option>
          ))}
        </select>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          aria-label="上一页"
          disabled={page <= 1}
          onClick={() => pages.setPage(page - 1)}
        >
          <ChevronLeft />
        </Button>
        <select
          aria-label="当前页码"
          value={page}
          disabled={count === 1}
          onChange={(e) => pages.setPage(+e.target.value)}
        >
          {(count <= 200
            ? Array.from({ length: count }, (_, i) => i + 1)
            : [
                ...new Set([
                  1,
                  ...Array.from({ length: 21 }, (_, i) => page + i - 10),
                  ...Array.from({ length: 19 }, (_, i) =>
                    Math.ceil((count * (i + 1)) / 20),
                  ),
                  count,
                ]),
              ]
                .filter((n) => n >= 1 && n <= count)
                .sort((a, b) => a - b)
          ).map((n) => (
            <option key={n} value={n}>
              第 {n} / {count} 页
            </option>
          ))}
        </select>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          aria-label="下一页"
          disabled={page >= count}
          onClick={() => pages.setPage(page + 1)}
        >
          <ChevronRight />
        </Button>
      </div>
    </nav>
  );
}
export function Quote({
  text,
  start,
  end,
}: {
  text: string;
  start?: number;
  end?: number;
}) {
  const chars = Array.from(text);
  if (start === undefined || end === undefined)
    return <blockquote>{text}</blockquote>;
  return (
    <blockquote>
      {chars.slice(0, start).join("")}
      <mark>{chars.slice(start, end).join("")}</mark>
      {chars.slice(end).join("")}
    </blockquote>
  );
}
export function Panel({
  title,
  icon,
  children,
  meta,
}: {
  title: string;
  icon?: React.ReactNode;
  children: React.ReactNode;
  meta?: string;
}) {
  return (
    <aside className="panel" aria-label={title}>
      <header>
        {icon}
        <h3>{title}</h3>
        {meta && <code>{meta}</code>}
      </header>
      <div className="panel-body" tabIndex={0} aria-label={title} role="region">
        {children}
      </div>
    </aside>
  );
}
