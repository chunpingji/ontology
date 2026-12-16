"use client";

import { useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  BookOpenText,
  ChevronRight,
  ExternalLink,
  Image as Picture,
  Maximize2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Feedback, Pager, Panel, Quote, SearchBox, usePages } from "./shared";
import { ConceptEditor } from "./concept-editor";
import { EvidenceEditor } from "./evidence-editor";
import { DefinitionBasis } from "./definition-field";
import {
  go,
  params,
  useData,
  type Concepts,
  type Concept,
  type Evidence,
  type Form,
  type Route,
  type Versions,
} from "@/lib/api";

function Proof({ ev }: { ev: Evidence }) {
  return (
    <figure className="proof">
      {ev.kind === "image" ? (
        <Dialog>
          <DialogTrigger asChild>
            <button className="figure-preview" aria-label="放大原图">
              {/* The evidence endpoint serves the original local image. */}
              <img src={ev.image} alt={ev.text} />
              <span>
                <Maximize2 size={14} /> 放大原图
              </span>
            </button>
          </DialogTrigger>
          <DialogContent className="image-dialog">
            <DialogTitle>{ev.location}</DialogTitle>
            <img src={ev.image} alt={ev.text} />
          </DialogContent>
        </Dialog>
      ) : (
        <Quote text={ev.text} start={ev.start} end={ev.end} />
      )}
      <figcaption>
        {ev.source}
        {ev.source_version && " · " + ev.source_version}
        <br />
        {ev.unit && <code>{ev.unit} · </code>}
        {ev.location}
        {ev.url && (
          <a href={ev.url} target="_blank" rel="noreferrer">
            打开出处 <ExternalLink size={12} />
          </a>
        )}
      </figcaption>
    </figure>
  );
}

export function AliasView({
  lib,
  route,
  version,
  currentVersion,
  refresh,
}: {
  lib: string;
  route: Route;
  version: string;
  currentVersion: string;
  refresh: () => void;
}) {
  const { data, error } = useData<{
    form: Form;
    concept: Pick<Concept, "id" | "name">;
    version: string;
  }>(
    "/libraries/" +
      lib +
      "/concepts/" +
      encodeURIComponent(route.id) +
      "/form?" +
      params({ version, writing: route.form }),
  );
  const item = data?.form;
  return (
    <>
      <button className="back" onClick={() => go("concepts")}>
        <ArrowLeft size={15} />
        返回概念索引
      </button>
      {!data ? (
        <Feedback error={error} />
      ) : !item ? (
        <Feedback text="该词库版本中没有这条写法。" />
      ) : (
        <>
          <div className="hero">
            <div>
              <div className="title-row">
                <h1>{item.text}</h1>
                <Badge variant="secondary">
                  {item.language} · {item.type}
                </Badge>
              </div>
              <p>
                所属概念　{data.concept.name}　
                <code>
                  {data.concept.id} · {data.version}
                </code>
              </p>
            </div>
            {data.version === currentVersion && (
              <EvidenceEditor
                lib={lib}
                concept={data.concept.id}
                forms={[item.text]}
                version={data.version}
                onSave={() => {
                  refresh();
                  go("versions");
                }}
              />
            )}
          </div>
          <div className="split">
            <section>
              <h2>原文证据</h2>
              {item.evidence.length ? (
                item.evidence.map((ev, i) => (
                  <div key={i}>
                    <h3 className="proof-kind">
                      {ev.kind === "image" ? "图片证据" : "文本证据"}
                    </h3>
                    <Proof ev={ev} />
                  </div>
                ))
              ) : (
                <Feedback text="这条写法的证据待补充。" />
              )}
            </section>
            <Panel title="证据出处" icon={<Picture size={17} />}>
              {!item.evidence.length && <p>待补充</p>}
              {item.evidence.map((ev, i) => (
                <p key={i}>
                  <strong>
                    {ev.source}
                    {ev.source_version && " · " + ev.source_version}
                  </strong>
                  <br />
                  {ev.url ? (
                    <a href={ev.url} target="_blank" rel="noreferrer">
                      {ev.location} ↗
                    </a>
                  ) : (
                    ev.location
                  )}
                </p>
              ))}
            </Panel>
          </div>
        </>
      )}
    </>
  );
}

export function ConceptIndex({
  lib,
  domain,
  version,
  setVersion,
  revision,
  refresh,
}: {
  lib: string;
  domain: string;
  version: string;
  setVersion: (v: string) => void;
  revision: number;
  refresh: () => void;
}) {
  const pages = usePages(),
    [q, setQ] = useState(""),
    [language, setLanguage] = useState(""),
    [selected, select] = useState("");
  const result = useData<Concepts>(
    "/libraries/" +
      lib +
      "/concepts?" +
      params({ q, version, language, page: pages.page, page_size: pages.size }),
    revision,
  );
  const history = useData<Versions>(
    "/libraries/" + lib + "/versions",
    revision,
  );
  const record =
    result.data?.items.find((r) => r.id === selected) || result.data?.items[0];
  return (
    <div className="split">
      <section className="list-pane" aria-label="概念索引">
        <div className="toolbar">
          <SearchBox
            value={q}
            hint="搜索规范名、其他写法或概念编号"
            onChange={(v) => {
              setQ(v);
              pages.reset();
            }}
          />
          <select
            aria-label="写法语言"
            value={language}
            onChange={(e) => {
              setLanguage(e.target.value);
              pages.reset();
            }}
          >
            <option value="">全部语言</option>
            <option value="zh">中文</option>
            <option value="en">英文</option>
            <option value="und">语言无关</option>
          </select>
          <select
            aria-label="查看词库版本"
            value={version}
            onChange={(e) => {
              setVersion(e.target.value);
              pages.reset();
            }}
          >
            <option value="">最新发布版</option>
            {history.data?.items.map((v) => (
              <option key={v.version}>{v.version}</option>
            ))}
          </select>
          <ConceptEditor lib={lib} refresh={refresh} />
        </div>
        {!result.data ? (
          <Feedback error={result.error} />
        ) : (
          <>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>规范名 / 英文</th>
                    <th>语义类型</th>
                    <th>写法数</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {result.data.items.map((r) => (
                    <tr
                      key={r.id}
                      data-selected={r.id === record?.id}
                      onClick={() => select(r.id)}
                    >
                      <td>
                        <button
                          className="table-title"
                          onClick={() => select(r.id)}
                        >
                          {r.name}
                        </button>
                        <small>{r.en || r.id}</small>
                      </td>
                      <td>{r.type}</td>
                      <td className="mono">
                        {
                          new Set(
                            [
                              r.name,
                              r.en,
                              ...r.forms.map((f) => f.text),
                            ].filter(Boolean),
                          ).size
                        }
                      </td>
                      <td>
                        <ChevronRight size={15} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!record && <Feedback text="没有匹配的概念。" />}
            <Pager data={result.data} pages={pages} label="概念索引分页" />
          </>
        )}
      </section>
      {record && (
        <Panel
          key={record.id}
          title="概念详情"
          meta={record.id}
          icon={<BookOpenText size={17} />}
        >
          <h2 className="lemma">{record.name}</h2>
          {record.en && <p className="english">{record.en}</p>}
          <Badge variant="outline">{record.type}</Badge>
          {(!version || version === history.data?.current) && (
            <Button
              variant="link"
              onClick={() => go("ontology", domain, "bindings", lib, record.id)}
            >
              本体映射
              <ArrowRight size={14} />
            </Button>
          )}
          <h4>定义</h4>
          <p>{record.definition}</p>
          {record.definition_origin && (
            <DefinitionBasis
              origin={record.definition_origin}
              edited={record.definition !== record.definition_origin.definition}
            />
          )}
          <h4>其他写法</h4>
          {record.forms.length ? (
            <div className="form-links">
              {record.forms.map((f) => (
                <button
                  key={f.text}
                  onClick={() =>
                    go(
                      "alias",
                      record.id,
                      f.text,
                      lib,
                      result.data?.version || version,
                    )
                  }
                >
                  <strong>{f.text}</strong>
                  <small>
                    {f.language} · {f.type}
                  </small>
                  <ChevronRight size={14} />
                </button>
              ))}
            </div>
          ) : (
            <p className="muted">暂无其他写法</p>
          )}
          {record.evidence?.map((ev, i) => (
            <Proof key={i} ev={ev} />
          ))}
          <div className="actions panel-link">
            {(!version || version === history.data?.current) && (
              <ConceptEditor
                lib={lib}
                record={
                  history.data?.draft.find((r) => r.id === record.id) || record
                }
                refresh={refresh}
              />
            )}
            <Button variant="link" onClick={() => go("graph")}>
              查看图谱抽取任务 <ArrowRight />
            </Button>
          </div>
        </Panel>
      )}
    </div>
  );
}
