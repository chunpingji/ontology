"use client";

import { useState } from "react";
import { Pencil, Plus, X } from "lucide-react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "./ui/dialog";
import { Feedback } from "./shared";
import { TypePicker } from "./type-picker";
import {
  DefinitionField,
  matchingSuggestion,
  type DefinitionDraft,
} from "./definition-field";
import { go, message, request, type Concept } from "@/lib/api";

export function ConceptEditor({
  lib,
  record,
  refresh,
  onSaved,
}: {
  lib: string;
  record?: Concept;
  refresh: () => void;
  onSaved?: (record: Concept) => void;
}) {
  const [open, setOpen] = useState(false),
    [name, setName] = useState(""),
    [en, setEn] = useState(""),
    [type, setType] = useState(""),
    [definition, setDefinition] = useState<DefinitionDraft>({ text: "" });
  const [forms, setForms] = useState<
      { text: string; language: string; type: string }[]
    >([]),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  function toggle(value: boolean) {
    if (value) {
      setName(record?.name || "");
      setEn(record?.en || "");
      setType(record?.type || "领域术语");
      setDefinition({ text: record?.definition || "" });
      setForms(
        record?.forms.map((f) => ({
          text: f.text,
          language: f.language,
          type: f.type,
        })) || [],
      );
      setError("");
    }
    setOpen(value);
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const saved = await request<Concept>(
        "/libraries/" + lib + "/drafts" + (record ? "/" + record.id : ""),
        {
          method: record ? "PUT" : "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name,
            en,
            type,
            definition: definition.text,
            definition_suggestion: matchingSuggestion(definition, name, type)
              ?.id,
            forms,
            original: record,
          }),
        },
      );
      setOpen(false);
      refresh();
      if (onSaved) onSaved(saved);
      else go("drafts", saved.id);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onOpenChange={toggle}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          {record ? <Pencil /> : <Plus />}
          {record ? "编辑概念" : "新增概念"}
        </Button>
      </DialogTrigger>
      <DialogContent className="concept-dialog" aria-describedby={undefined}>
        <DialogTitle>{record ? "编辑概念" : "新增概念"}</DialogTitle>
        <form className="editor" onSubmit={save}>
          <label>
            规范名
            <Input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            英文规范名
            <Input value={en} onChange={(e) => setEn(e.target.value)} />
          </label>
          <TypePicker lib={lib} value={type} change={setType} />
          {record ? (
            <label>
              定义
              <textarea
                required
                value={definition.text}
                onChange={(e) => setDefinition({ text: e.target.value })}
              />
            </label>
          ) : (
            <DefinitionField
              lib={lib}
              name={name}
              semanticType={type}
              draft={definition}
              change={setDefinition}
            />
          )}
          <fieldset>
            <legend>其他写法</legend>
            {forms.map((f, i) => (
              <div className="alias-edit" key={i}>
                <Input
                  aria-label="写法"
                  required
                  value={f.text}
                  onChange={(e) =>
                    setForms(
                      forms.map((v, j) =>
                        j === i ? { ...v, text: e.target.value } : v,
                      ),
                    )
                  }
                />
                <select
                  aria-label="语言"
                  value={f.language}
                  onChange={(e) =>
                    setForms(
                      forms.map((v, j) =>
                        j === i ? { ...v, language: e.target.value } : v,
                      ),
                    )
                  }
                >
                  {["中文", "英文", "语言无关"].map((l) => (
                    <option key={l}>{l}</option>
                  ))}
                </select>
                <Input
                  aria-label="写法类型"
                  required
                  value={f.type}
                  onChange={(e) =>
                    setForms(
                      forms.map((v, j) =>
                        j === i ? { ...v, type: e.target.value } : v,
                      ),
                    )
                  }
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label="删除写法"
                  onClick={() => setForms(forms.filter((_, j) => j !== i))}
                >
                  <X />
                </Button>
              </div>
            ))}
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() =>
                setForms([
                  ...forms,
                  { text: "", language: "中文", type: "同义词" },
                ])
              }
            >
              <Plus />
              添加写法
            </Button>
          </fieldset>
          {error && <Feedback error={error} />}
          <Button disabled={busy}>保存至草稿</Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
