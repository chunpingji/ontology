"use client";
import { useState } from "react";
import { Tags } from "lucide-react";
import type { Named } from "@/lib/api";
import {
  attributeRules,
  attributeType,
  dataTypes,
  type Attribute,
  type PublishedAttribute,
} from "@/lib/ontology-map";
import { Feedback, Panel } from "./shared";
import { Button } from "./ui/button";
import { Badge } from "./ui/badge";

export function AttributeSummary({
  property: p,
  classes,
  proposed,
}: {
  property: Attribute;
  classes: Named[];
  proposed?: boolean;
}) {
  return (
    <>
      <h2 className="lemma">
        {p.name}{" "}
        <Badge variant="secondary">
          {proposed ? "拟" : ""}
          {p.enabled ? "启用" : "停用"}
        </Badge>
      </h2>
      <p>{p.definition}</p>
      <h4>所属类与取值类型</h4>
      <p className="onto-path">
        {classes.find((c) => c.id === p.class_id)?.name ||
          "待核 · " + p.class_id}{" "}
        → {attributeType(p)}
      </p>
      <h4>取值约束</h4>
      <p>{attributeRules(p)}</p>
    </>
  );
}

export function AttributeEditor({
  classes,
  record,
  initialClass,
  submit,
  cancel,
  error,
  busy,
}: {
  classes: Named[];
  record?: PublishedAttribute;
  initialClass?: string;
  submit: (body: object) => Promise<void>;
  cancel: () => void;
  error: string;
  busy: boolean;
}) {
  const [datatype, setType] = useState<string>(record?.datatype ?? "string");
  const numeric = datatype === "integer" || datatype === "decimal";
  const owner = record?.class_id || initialClass || "";
  return (
    <Panel
      title={record ? "修订数据属性" : "新增数据属性"}
      icon={<Tags size={16} />}
    >
      <form
        className="editor onto-editor"
        onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          void submit({
            ...Object.fromEntries(fields),
            id: record?.id,
            base: record?.revision ?? 0,
            min_count: Number(fields.get("min_count")),
            max_count: fields.get("max_count")
              ? Number(fields.get("max_count"))
              : null,
            allowed_values: String(fields.get("allowed_values") || "")
              .split(/\r?\n/)
              .map((s) => s.trim())
              .filter(Boolean),
            enabled: fields.get("enabled") !== "off",
          });
        }}
      >
        <label>
          所属类
          <select name="class_id" required defaultValue={owner}>
            <option value="">请选择生效类</option>
            {owner && !classes.some((c) => c.id === owner) && (
              <option value={owner}>待核 · {owner}</option>
            )}
            {classes.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          属性名称
          <input
            name="name"
            required
            maxLength={80}
            placeholder="例如，有效期"
            defaultValue={record?.name}
          />
        </label>
        <label>
          属性定义
          <textarea
            name="definition"
            required
            maxLength={1500}
            rows={2}
            defaultValue={record?.definition}
            placeholder="说明属性的含义和适用范围"
          />
        </label>
        <div className="onto-pair">
          <label>
            数据类型
            <select
              name="datatype"
              value={datatype}
              onChange={(e) => setType(e.target.value)}
            >
              {Object.entries(dataTypes).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {numeric && (
            <label>
              单位
              <input
                name="unit"
                maxLength={50}
                defaultValue={record?.unit}
                placeholder="可选，例如月"
              />
            </label>
          )}
        </div>
        {numeric && (
          <div className="onto-pair">
            <label>
              下限
              <input
                name="minimum"
                type="number"
                step={datatype === "integer" ? 1 : "any"}
                defaultValue={record?.minimum}
                placeholder="不限"
              />
            </label>
            <label>
              上限
              <input
                name="maximum"
                type="number"
                step={datatype === "integer" ? 1 : "any"}
                defaultValue={record?.maximum}
                placeholder="不限"
              />
            </label>
          </div>
        )}
        {datatype === "string" && (
          <label>
            枚举值（可选）
            <textarea
              name="allowed_values"
              rows={2}
              defaultValue={record?.allowed_values.join("\n")}
              placeholder="每行一个可选值，留空表示不限"
            />
          </label>
        )}
        <div className="onto-pair">
          <label>
            最少取值数
            <input
              type="number"
              name="min_count"
              required
              min={0}
              defaultValue={record?.min_count ?? 0}
            />
          </label>
          <label>
            最多取值数
            <input
              type="number"
              name="max_count"
              min={1}
              defaultValue={record?.max_count ?? ""}
              placeholder="不限"
            />
          </label>
        </div>
        <small>
          基数约束每个实例可以有多少个值。最少 0 表示可选，最多留空表示不限。
        </small>
        {record && (
          <label>
            发布后状态
            <select name="enabled" defaultValue={record.enabled ? "on" : "off"}>
              <option value="on">启用</option>
              <option value="off">停用</option>
            </select>
          </label>
        )}
        <label>
          变更理由
          <input name="note" maxLength={1000} />
        </label>
        {error && <Feedback error={error} />}
        <div className="actions">
          <Button type="submit" disabled={busy || !classes.length}>
            提交审核
          </Button>
          <Button type="button" variant="outline" onClick={cancel}>
            取消
          </Button>
        </div>
        {!classes.length && <small>请先在语义类型中建立生效类。</small>}
      </form>
    </Panel>
  );
}
