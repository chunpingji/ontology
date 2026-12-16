"use client";

import { useState } from "react";
import { Plus } from "lucide-react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "./ui/dialog";
import { Feedback } from "./shared";
import { message, post } from "@/lib/api";

export function EvidenceEditor({
  lib,
  concept,
  forms,
  version,
  onSave,
}: {
  lib: string;
  concept: string;
  forms: string[];
  version: string;
  onSave: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState("text");
  const [writing, setWriting] = useState(forms[0] || "");
  const [excerpt, setExcerpt] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const count = writing ? excerpt.split(writing).length - 1 : 0;

  async function save(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (kind === "text" && !count) {
      setError("原文摘录中需要包含所选写法");
      return;
    }
    const data = new FormData(e.currentTarget);
    data.set("writing", writing);
    data.set("version", version);
    setBusy(true);
    setError("");
    try {
      await post(
        "/libraries/" + lib + "/drafts/" + concept + "/evidence",
        data,
      );
      setOpen(false);
      onSave();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (busy) return;
        if (value) {
          setKind("text");
          setWriting(forms[0] || "");
          setExcerpt("");
          setError("");
        }
        setOpen(value);
      }}
    >
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <Plus />
          补充证据
        </Button>
      </DialogTrigger>
      <DialogContent className="concept-dialog" aria-describedby={undefined}>
        <DialogTitle>补充写法证据</DialogTitle>
        <form className="editor" onSubmit={save}>
          <label>
            写法
            <select
              value={writing}
              onChange={(e) => setWriting(e.target.value)}
            >
              {forms.map((word) => (
                <option key={word}>{word}</option>
              ))}
            </select>
          </label>
          <label>
            证据类型
            <select
              name="kind"
              value={kind}
              onChange={(e) => setKind(e.target.value)}
            >
              <option value="text">文本证据</option>
              <option value="image">图片证据</option>
            </select>
          </label>
          {kind === "text" ? (
            <>
              <label>
                原文摘录
                <textarea
                  required
                  name="excerpt"
                  value={excerpt}
                  onChange={(e) => setExcerpt(e.target.value)}
                />
              </label>
              {count > 1 && (
                <label>
                  要高亮的位置
                  <select name="occurrence" key={writing + excerpt}>
                    {Array.from({ length: count }, (_, i) => (
                      <option key={i} value={i + 1}>
                        第 {i + 1} 处
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </>
          ) : (
            <>
              <label>
                原图（PNG、JPEG 或 WebP）
                <Input
                  type="file"
                  name="image"
                  required
                  accept="image/png,image/jpeg,image/webp"
                />
              </label>
              <label>
                图注
                <Input name="excerpt" />
              </label>
            </>
          )}
          <label>
            文献题名
            <Input name="source" required />
          </label>
          <label>
            文献版本或编号
            <Input name="source_version" />
          </label>
          <label>
            页码、段落或图号
            <Input name="location" required />
          </label>
          <label>
            出处链接
            <Input name="url" type="url" placeholder="https://" />
          </label>
          {error && <Feedback error={error} />}
          <Button disabled={busy}>保存证据至草稿</Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
