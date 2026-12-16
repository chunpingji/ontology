"use client";

import { useState } from "react";
import {
  Archive,
  ArchiveRestore,
  Download,
  FileText,
  Layers,
  Pencil,
  Plus,
  Upload,
} from "lucide-react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogTitle } from "./ui/dialog";
import { Feedback, Pager, Panel, SearchBox, Status, usePages } from "./shared";
import {
  go,
  message,
  params,
  post,
  request,
  stamp,
  useData,
  type Catalog,
  type Named,
  type Notify,
  type Paged,
} from "@/lib/api";

export type CorpusVersion = Named & {
  asset: string;
  domain: string;
  title: string;
  number: number;
  digest: string;
  size: number;
  note: string;
  created: string;
  unit_count: number;
  error: string | null;
  category: string;
  source: string;
};
type Asset = {
  id: string;
  title: string;
  category: string;
  source: string;
  updated: string;
  archived: number;
  revision: number;
  versions: CorpusVersion[];
};
type Usage = {
  tasks: (Named & {
    kind: string;
    library: string;
    library_name: string;
    status: string;
  })[];
  concepts: (Named & { library: string })[];
  candidates: number;
  types: (Named & { status: string; reason: string })[];
};
type Unit = { code: string; location: string; text: string };
type Mode = "upload" | "version" | "edit" | "archive" | "restore";
const cap: Record<Mode, string> = {
  upload: "上传语料",
  version: "上传新版本",
  edit: "编辑资料",
  archive: "归档",
  restore: "恢复",
};
const size = (b: number) =>
  b < 1024
    ? b + " B"
    : b < 1048576
      ? (b / 1024).toFixed(1) + " KB"
      : (b / 1048576).toFixed(1) + " MB";
const rootOf = (domain: string) =>
  "/domains/" + encodeURIComponent(domain) + "/corpus";

export function CorpusPicker({
  items,
  selected,
  choose,
  disabled = false,
  max,
}: {
  items: CorpusVersion[];
  selected: string[];
  choose: (ids: string[]) => void;
  disabled?: boolean;
  max?: number;
}) {
  const [q, search] = useState(""),
    [versions, pick] = useState<Record<string, string>>({});
  const groups = new Map<string, CorpusVersion[]>();
  for (const v of items) {
    if (!groups.has(v.asset)) groups.set(v.asset, []);
    groups.get(v.asset)!.push(v);
  }
  const visible = Array.from(groups.values()).filter((group) =>
    group.some((v) =>
      [v.title, v.name, v.source, v.category]
        .join(" ")
        .toLowerCase()
        .includes(q.toLowerCase().trim()),
    ),
  );
  return (
    <div className="corpus-picker">
      <SearchBox value={q} hint="查找领域语料" onChange={search} />
      <div className="corpus-options">
        {visible.map((group) => {
          const checked = group.find((v) => selected.includes(v.id));
          const v =
            checked ||
            group.find((i) => i.id === versions[group[0].asset]) ||
            group[0];
          return (
            <div className="corpus-option" key={v.asset}>
              <label className="check-line">
                <input
                  type="checkbox"
                  checked={!!checked}
                  disabled={
                    disabled || (!checked && !!max && selected.length >= max)
                  }
                  onChange={(e) => {
                    pick({ ...versions, [v.asset]: v.id });
                    choose(
                      e.target.checked
                        ? [...selected, v.id]
                        : selected.filter((k) => k !== v.id),
                    );
                  }}
                />
                <span>
                  {v.title}
                  <small>
                    {v.category && v.category + " · "}
                    {v.unit_count} 个原文单元 · {v.digest.slice(0, 8)}
                  </small>
                </span>
              </label>
              <select
                aria-label={v.title + " 版本"}
                value={v.id}
                disabled={disabled}
                onChange={(e) => {
                  pick({ ...versions, [v.asset]: e.target.value });
                  if (checked)
                    choose(
                      selected.map((k) =>
                        k === checked.id ? e.target.value : k,
                      ),
                    );
                }}
              >
                {group.map((i) => (
                  <option key={i.id} value={i.id}>
                    v{i.number} · {size(i.size)}
                  </option>
                ))}
              </select>
            </div>
          );
        })}
        {!visible.length && (
          <Feedback text={q ? "没有匹配的语料。" : "本领域还没有可选语料。"} />
        )}
      </div>
    </div>
  );
}

function FileDialog({
  mode,
  file,
  root,
  close,
  saved,
}: {
  mode: Mode;
  file?: Asset;
  root: string;
  close: () => void;
  saved: (version: string, notice: string, archived: boolean) => void;
}) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const form = new FormData(e.currentTarget);
    try {
      if (mode === "upload") {
        const reply = await post<{
          items: { id: string; duplicate: boolean }[];
        }>(root, form);
        const reused = reply.items.filter((i) => i.duplicate).length;
        saved(
          reply.items[0].id,
          "新增 " +
            (reply.items.length - reused) +
            " 份语料 · 复用 " +
            reused +
            " 份",
          false,
        );
      } else if (file) {
        const path = root + "/" + file.id;
        if (mode === "version") {
          form.append("revision", String(file.revision));
          const v = await post<CorpusVersion>(path + "/versions", form);
          saved(v.id, "已上传 v" + v.number, false);
        } else {
          const archived = mode === "archive";
          const fields = {
            title: form.get("title") ?? file.title,
            category: form.get("category") ?? file.category,
            source: form.get("source") ?? file.source,
            archived,
            revision: file.revision,
          };
          await request(path, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(fields),
          });
          saved(
            file.versions[0].id,
            mode === "edit" ? "已更新语料资料" : "语料已" + cap[mode],
            archived,
          );
        }
      }
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v && !busy) close();
      }}
    >
      <DialogContent className="concept-dialog" aria-describedby={undefined}>
        <DialogTitle>{cap[mode]}</DialogTitle>
        <form className="editor corpus-form" onSubmit={submit}>
          {mode !== "upload" && file && <strong>{file.title}</strong>}
          {(mode === "upload" || mode === "version") && (
            <>
              <label>
                {mode === "upload" ? "选择文档（可多选）" : "选择修订文件"}
                <Input
                  name={mode === "upload" ? "files" : "file"}
                  type="file"
                  multiple={mode === "upload"}
                  accept=".txt,.docx"
                  required
                />
              </label>
              <small>
                支持 UTF-8 TXT 和 DOCX。
                {mode === "upload"
                  ? "按文件内容去重。同名不同内容将独立建档，更新原文请用“上传新版本”。"
                  : "旧版本及其任务、证据将继续保留。"}
              </small>
            </>
          )}
          {mode === "version" && (
            <label>
              修订说明
              <Input
                name="note"
                maxLength={500}
                placeholder="本次更新了哪些内容？"
              />
            </label>
          )}
          {mode === "edit" && (
            <label>
              语料标题
              <Input
                name="title"
                defaultValue={file?.title}
                required
                maxLength={500}
              />
            </label>
          )}
          {(mode === "edit" || mode === "upload") && (
            <>
              <label>
                分类
                <Input
                  name="category"
                  maxLength={80}
                  defaultValue={file?.category}
                  placeholder="例如 研究报告、行业标准"
                />
              </label>
              <label>
                来源
                <Input
                  name="source"
                  maxLength={500}
                  defaultValue={file?.source}
                  placeholder="发布机构、出处或来源链接"
                />
              </label>
            </>
          )}
          {mode === "archive" && (
            <p>
              归档后，全部版本从新任务和 AI
              生成的选项中移除。已提交任务、原文与历史引用仍然可查，之后可恢复。
            </p>
          )}
          {mode === "restore" && (
            <p>恢复后，领域内各词库和语义类型可以再次使用这份语料。</p>
          )}
          {error && <Feedback error={error} />}
          <div className="actions">
            <Button type="submit" disabled={busy}>
              {busy
                ? "正在保存…"
                : mode === "edit"
                  ? "保存修改"
                  : "确认" + cap[mode]}
            </Button>
            <Button
              type="button"
              disabled={busy}
              variant="outline"
              onClick={close}
            >
              取消
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Preview({ path, unit = "" }: { path: string; unit?: string }) {
  const pages = usePages(3),
    [q, search] = useState(unit);
  const { data, error } = useData<Paged<Unit>>(
    path + "/units?" + params({ q, page: pages.page, page_size: pages.size }),
  );
  return (
    <>
      <div className="toolbar">
        <SearchBox
          value={q}
          hint="搜索原文、段落号或表格坐标"
          onChange={(s) => {
            search(s);
            pages.reset();
          }}
        />
      </div>
      {!data ? (
        <Feedback error={error} />
      ) : (
        <>
          {data.items.map((u) => {
            const index = q.trim()
              ? u.text.toLowerCase().indexOf(q.trim().toLowerCase())
              : -1;
            const end = index + q.trim().length;
            return (
              <div className="corpus-unit" key={u.code}>
                <small>
                  <code>{u.code}</code> · {u.location}
                </small>
                <p>
                  {index < 0 ? (
                    u.text
                  ) : (
                    <>
                      {u.text.slice(0, index)}
                      <mark>{u.text.slice(index, end)}</mark>
                      {u.text.slice(end)}
                    </>
                  )}
                </p>
              </div>
            );
          })}
          {!data.total && <Feedback text="未找到匹配的原文。" />}
          <Pager data={data} pages={pages} label="语料正文分页" />
        </>
      )}
    </>
  );
}

function References({
  usage,
  domain,
  catalog,
}: {
  usage: Usage;
  domain: string;
  catalog: Catalog;
}) {
  return (
    <div className="corpus-refs">
      <h4>
        关联任务 · {usage.tasks.length}　候选 · {usage.candidates} 处
      </h4>
      {usage.tasks.map((t) => (
        <div className="change" key={t.id}>
          <button
            className="text-link"
            onClick={() => go(t.kind === "graph" ? "graph-task" : "task", t.id)}
          >
            {t.id}　{t.name}
          </button>
          <small>
            {t.library_name} · {t.kind === "graph" ? "图谱抽取" : "术语发现"}　
            <Status value={t.status} />
          </small>
        </div>
      ))}
      <h4>语义类型 · {usage.types.length}</h4>
      {usage.types.map((t) => (
        <div className="corpus-ref" key={t.id}>
          <button
            className="text-link"
            onClick={() => go("types", domain, t.id)}
          >
            {t.name}
          </button>
          <small>{t.reason}</small>
        </div>
      ))}
      <h4>概念证据 · {usage.concepts.length}</h4>
      {usage.concepts.map((t) => (
        <div className="corpus-ref" key={t.library + t.id}>
          <span>{t.name}</span>
          <small>
            {catalog.libraries.find((l) => l.id === t.library)?.name} · {t.id}
          </small>
        </div>
      ))}
    </div>
  );
}

function Inspector({
  file,
  initial,
  unit,
  catalog,
  domain,
  scope,
  library,
  edit,
  revision,
}: {
  file: Asset;
  initial: string;
  unit?: string;
  catalog: Catalog;
  domain: string;
  scope: (id: string) => void;
  library: string;
  edit: (a: Mode) => void;
  revision: number;
}) {
  const [key, select] = useState(initial),
    [tab, show] = useState("preview");
  const v = file.versions.find((i) => i.id === key) || file.versions[0];
  const path = rootOf(domain) + "/" + file.id + "/versions/" + v.id;
  const { data: usage, error } = useData<Usage>(
    tab === "references" ? path + "/usage" : null,
    revision,
  );
  const libs = catalog.libraries.filter((l) => l.domain === domain);
  const chosen = libs.find((l) => l.id === library) || libs[0];
  const start = (kind: string) => {
    scope(chosen.id);
    go(kind, v.id);
  };
  return (
    <Panel
      title="语料详情"
      icon={<FileText size={17} />}
      meta={file.archived ? "已归档" : "v" + v.number}
    >
      <h2>{file.title}</h2>
      <p className="muted">
        {file.category || "未分类"} · {file.source || "未填写来源"}
      </p>
      <div className="corpus-version">
        <select
          aria-label="查看语料版本"
          value={v.id}
          onChange={(e) => select(e.target.value)}
        >
          {file.versions.map((i, k) => (
            <option key={i.id} value={i.id}>
              v{i.number}
              {!k ? "（最新）" : ""} · {stamp(i.created).slice(0, 10)}
            </option>
          ))}
        </select>
        <a href={"/api" + path + "/source"} download>
          <Download size={15} />
          下载原文
        </a>
      </div>
      <small>
        {v.name} · {size(v.size)} · {v.unit_count} 个原文单元
      </small>
      <details className="corpus-hash">
        <summary>SHA-256　{v.digest.slice(0, 16)}…</summary>
        <code>{v.digest}</code>
      </details>
      {v.note && <p className="muted">{v.note}</p>}
      <div className="actions corpus-controls">
        {file.archived ? (
          <Button variant="outline" size="sm" onClick={() => edit("restore")}>
            <ArchiveRestore />
            恢复
          </Button>
        ) : (
          <>
            <Button variant="outline" size="sm" onClick={() => edit("version")}>
              <Plus />
              上传新版本
            </Button>
            <Button variant="outline" size="sm" onClick={() => edit("edit")}>
              <Pencil />
              编辑资料
            </Button>
            <Button variant="ghost" size="sm" onClick={() => edit("archive")}>
              <Archive />
              归档
            </Button>
          </>
        )}
      </div>
      {!file.archived && !v.error && (
        <div className="corpus-use">
          <div className="corpus-version">
            <strong>使用 v{v.number}</strong>
            {chosen && (
              <select
                aria-label="使用语料的词库"
                value={chosen.id}
                onChange={(e) => scope(e.target.value)}
              >
                {libs.map((l) => (
                  <option value={l.id} key={l.id}>
                    {l.name}
                  </option>
                ))}
              </select>
            )}
          </div>
          <div className="actions">
            {chosen && (
              <>
                <button className="text-link" onClick={() => start("new")}>
                  提交发现任务
                </button>
                <button
                  className="text-link"
                  onClick={() => start("graph-new")}
                >
                  图谱抽取
                </button>
              </>
            )}
            <button
              className="text-link"
              onClick={() => go("types", domain, v.id)}
            >
              生成语义类型
            </button>
          </div>
        </div>
      )}
      <nav className="subtabs" aria-label="语料详情页签">
        {[
          ["preview", "原文预览"],
          ["versions", "版本记录"],
          ["references", "引用情况"],
        ].map(([id, title]) => (
          <button key={id} aria-pressed={id === tab} onClick={() => show(id)}>
            {title}
          </button>
        ))}
      </nav>
      {tab === "preview" &&
        (v.error ? (
          <Feedback error={v.error} />
        ) : (
          <Preview path={path} key={v.id} unit={v.id === initial ? unit : ""} />
        ))}
      {tab === "references" &&
        (usage ? (
          <References usage={usage} domain={domain} catalog={catalog} />
        ) : (
          <Feedback error={error} />
        ))}
      {tab === "versions" &&
        file.versions.map((i) => (
          <div className="change" key={i.id}>
            <button
              className="text-link"
              onClick={() => {
                select(i.id);
                show("preview");
              }}
            >
              v{i.number}　{i.name}
            </button>
            <small>
              {stamp(i.created)} · {size(i.size)}{" "}
              {i.id === v.id ? " · 正在查看" : ""}
            </small>
            {i.note && <p>{i.note}</p>}
          </div>
        ))}
    </Panel>
  );
}

export type StandardSource = Named & {
  publisher: string;
  category: string;
  url: string;
  formats: string;
  versions: {
    id: string;
    release: string;
    name: string;
    note: string;
    url: string | null;
    digest: string;
    size: number;
    units: number;
    entries: number;
    edition: string | null;
    created: string;
  }[];
};

function StandardCorpus({
  domain,
  initial,
  revision,
  refresh,
  notify,
}: {
  domain: string;
  initial?: string;
  revision: number;
  refresh: () => void;
  notify: Notify;
}) {
  const { data, error } = useData<StandardSource[]>("/standards", revision);
  const [selected, select] = useState(""),
    [busy, wait] = useState(false),
    [problem, setProblem] = useState("");
  if (!data) return <Feedback error={error} />;
  const source =
    data.find((i) => i.id === initial) ||
    data.find((i) => i.versions.length) ||
    data[0];
  const v =
    source.versions.find((v) => v.id === selected) || source.versions[0];
  async function upload(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    wait(true);
    setProblem("");
    try {
      const result = await post<{ id: string; duplicate: boolean }>(
        "/standards/" + source.id,
        new FormData(form),
      );
      select(result.id);
      refresh();
      form.reset();
      notify(
        result.duplicate
          ? "原件已存在，已定位到对应版本"
          : "原件已入库并完成索引",
      );
    } catch (e) {
      setProblem(message(e));
    } finally {
      wait(false);
    }
  }
  return (
    <div className="split vocab-split">
      <section aria-label="标准来源" className="vocab-nav">
        <h3>
          平台共享 · 已入库 {data.filter((s) => s.versions.length).length} /{" "}
          {data.length}
        </h3>
        {data.map((s) => (
          <button
            key={s.id}
            aria-pressed={source.id === s.id}
            onClick={() => go("corpus", domain, "standards", s.id)}
          >
            <span>
              <strong>{s.name}</strong>
              <small>{s.category}</small>
            </span>
            <span className={s.versions.length ? "vocab-on" : ""}>
              {s.versions.length ? "已入库" : "待导入"}
            </span>
          </button>
        ))}
        <p>
          标准原件由平台共享。结构化词表按领域启用，原件不会自动进入发现任务。
        </p>
      </section>
      <section
        className="vocab-detail"
        key={source.id}
        aria-label="标准语料详情"
      >
        <div className="vocab-title">
          <div>
            <h2>{source.name}</h2>
            <a href={source.url} target="_blank" rel="noreferrer">
              {source.publisher} ↗
            </a>
          </div>
          {v && (
            <Button variant="outline" asChild>
              <a href={"/api/standards/" + v.id + "/source"} download>
                <Download />
                下载原件
              </a>
            </Button>
          )}
        </div>
        {v && (
          <>
            <div className="vocab-info">
              <select
                aria-label="标准版本"
                value={v.id}
                onChange={(e) => select(e.target.value)}
              >
                {source.versions.map((r) => (
                  <option value={r.id} key={r.id}>
                    {r.release} · {r.name}
                  </option>
                ))}
              </select>
              <span>{v.units.toLocaleString()} 个原文单元</span>
              {v.entries > 0 && (
                <span>{v.entries.toLocaleString()} 条写法</span>
              )}
              <small title={v.digest}>
                {size(v.size)} · SHA-256 {v.digest.slice(0, 12)}
              </small>
            </div>
            {v.note && (
              <p className="vocab-provenance">
                {v.note}{" "}
                {v.url && (
                  <a href={v.url} target="_blank" rel="noreferrer">
                    核对来源 ↗
                  </a>
                )}
              </p>
            )}
            <div className="actions">
              {v.edition && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => go("lexicons", "std-" + source.id)}
                >
                  查看专业词表
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                onClick={() => go("lexicons", "review", v.id)}
              >
                从此版本提取术语
              </Button>
            </div>
          </>
        )}
        <details open={!v} className="vocab-upload">
          <summary>
            {v ? "导入其他版本或分册" : "待导入 · 尚未提供标准原件"}
          </summary>
          <form className="editor" onSubmit={upload}>
            <p>
              请上传可在本平台共享的授权资料，单份上限 128 MiB。支持{" "}
              {source.formats
                .split(",")
                .map((s) => s.slice(1).toUpperCase())
                .join("、")}
              。
              {source.id === "mesh"
                ? " XML 采用 NLM DescriptorRecordSet。"
                : source.id === "agrovoc"
                  ? " 支持 FAO Core NT ZIP、SKOS RDF/XML 中英文首选名及别名。"
                  : source.id === "edqm"
                    ? " JSON 采用 EDQM CodeSystem 结构。"
                    : ""}
            </p>
            <small>
              TXT、DOCX 和文字版 PDF 用于原文检索与提取。UTF-8
              表格可使用表头“写法、分类、编码、首选名”。EDQM、MeSH 和 AGROVOC
              表格须有编码。
            </small>
            <label>
              版本或分册
              <Input
                name="release"
                required
                maxLength={120}
                placeholder="填写原件上的版本号及分册"
              />
            </label>
            <label>
              原始文件
              <Input type="file" required name="file" accept={source.formats} />
            </label>
            {problem && <Feedback error={problem} />}
            <Button disabled={busy} type="submit">
              <Upload />
              {busy ? "正在建立索引…" : "导入标准原件"}
            </Button>
          </form>
        </details>
        {v && <Preview key={v.id} path={"/standards/" + v.id} />}
      </section>
    </div>
  );
}

export function Corpus({
  domain,
  initial,
  unit,
  library,
  catalog,
  scope,
  revision,
  refresh,
  notify,
}: {
  domain: string;
  initial: string;
  unit?: string;
  library: string;
  catalog: Catalog;
  scope: (id: string) => void;
  revision: number;
  refresh: () => void;
  notify: Notify;
}) {
  const standards = initial === "standards";
  const root = rootOf(domain);
  const { data, error } = useData<{ items: Asset[] }>(root, revision);
  const pages = usePages(),
    [query, search] = useState(""),
    [category, filter] = useState(""),
    [form, edit] = useState<Mode>(),
    [archived, archive] = useState<boolean | undefined>(
      initial === "archived" ? true : undefined,
    ),
    [active, select] = useState(initial === "archived" ? "" : initial);
  const all = data?.items || [];
  const target = all.find((f) => f.versions.some((v) => v.id === active));
  const tab =
    archived ??
    !!(target || all.find((f) => f.versions.some((v) => v.id === initial)))
      ?.archived;
  const group = all.filter((i) => !!i.archived === tab);
  const files = group.filter(
    (i) =>
      (!category || i.category === category) &&
      [
        i.title,
        i.category,
        i.source,
        ...i.versions.flatMap((v) => [v.name, v.digest]),
      ]
        .join(" ")
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const index = target ? files.indexOf(target) : -1;
  const page =
    index >= 0
      ? Math.floor(index / pages.size) + 1
      : Math.max(1, Math.min(pages.page, Math.ceil(files.length / pages.size)));
  const rows = files.slice((page - 1) * pages.size, page * pages.size);
  const missing =
    !!initial && initial !== "archived" && active === initial && !target;
  const current = missing
    ? undefined
    : rows.find((f) => f.id === target?.id) || rows[0];
  function reset(a: boolean) {
    if (standards) {
      go("corpus", domain, a ? "archived" : "");
      return;
    }
    archive(a);
    search("");
    filter("");
    select("");
    pages.reset();
  }
  return (
    <>
      <div className="context">
        <Layers size={15} />
        <span>领域</span>
        <select
          aria-label="当前领域"
          value={domain}
          onChange={(e) => {
            const id = e.target.value;
            const l = catalog.libraries.find((i) => i.domain === id);
            if (l) scope(l.id);
            go("corpus", id, ...(standards ? ["standards", unit || ""] : []));
          }}
        >
          {catalog.domains.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </select>
      </div>
      <div className="hero">
        <div>
          <h1>领域语料库</h1>
          <p>
            {standards
              ? "平台共享的制药与医学标准原件"
              : "领域内 " +
                catalog.libraries.filter((l) => l.domain === domain).length +
                " 个词库共享 · " +
                all.length +
                " 份语料"}
          </p>
        </div>
        {!standards && (
          <Button onClick={() => edit("upload")}>
            <Upload />
            上传语料
          </Button>
        )}
      </div>
      <nav className="tabs" aria-label="语料范围">
        {[false, true].map((a) => (
          <button
            key={String(a)}
            aria-current={!standards && tab === a ? "page" : undefined}
            onClick={() => reset(a)}
          >
            {a ? "已归档" : "使用中"}
            <small>{all.filter((i) => !!i.archived === a).length}</small>
          </button>
        ))}
        <button
          aria-current={standards ? "page" : undefined}
          onClick={() => go("corpus", domain, "standards")}
        >
          标准语料
        </button>
      </nav>
      {standards ? (
        <StandardCorpus
          {...{ domain, initial: unit, revision, refresh, notify }}
        />
      ) : !data ? (
        <Feedback error={error} />
      ) : (
        <div className="split corpus-split">
          <section className="list-pane" aria-label="语料列表">
            <div className="toolbar">
              <SearchBox
                hint="搜索标题、文件名、来源或 SHA-256"
                value={query}
                onChange={(v) => {
                  search(v);
                  select("");
                  pages.reset();
                }}
              />
              <select
                aria-label="语料分类"
                value={category}
                onChange={(e) => {
                  filter(e.target.value);
                  select("");
                  pages.reset();
                }}
              >
                <option value="">全部分类</option>
                {[...new Set(group.map((i) => i.category).filter(Boolean))].map(
                  (c) => (
                    <option key={c}>{c}</option>
                  ),
                )}
              </select>
            </div>
            <div
              className="table-scroll"
              key={JSON.stringify([tab, query, category, page, pages.size])}
            >
              <table>
                <thead>
                  <tr>
                    <th>语料名称</th>
                    <th>分类</th>
                    <th>最新版本</th>
                    <th>更新时间</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((file) => {
                    const v = file.versions[0];
                    return (
                      <tr
                        key={file.id}
                        data-selected={current?.id === file.id}
                        onClick={() => select(v.id)}
                      >
                        <td>
                          <button
                            className="table-title"
                            onClick={() => select(v.id)}
                          >
                            {file.title}
                          </button>
                          <small>
                            {v.name.split(".").pop()?.toUpperCase()} ·{" "}
                            {size(v.size)} ·{" "}
                            {v.error
                              ? "解析失败"
                              : v.unit_count + " 个原文单元"}
                          </small>
                        </td>
                        <td>{file.category || "未分类"}</td>
                        <td>
                          <code>v{v.number}</code>
                        </td>
                        <td>
                          {stamp(file.updated).slice(0, 10)}
                          <small>{stamp(file.updated).slice(11)}</small>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {!files.length && (
              <Feedback
                text={
                  query || category
                    ? "未找到匹配的语料。"
                    : tab
                      ? "暂无已归档语料。"
                      : "上传 TXT 或 DOCX，供同领域的词库和语义类型复用。"
                }
              />
            )}
            <Pager
              pages={{
                ...pages,
                setPage: (n) => {
                  select("");
                  pages.setPage(n);
                },
                setSize: (n) => {
                  select("");
                  pages.setSize(n);
                },
              }}
              data={{ page, page_size: pages.size, total: files.length }}
              label="语料列表分页"
            />
          </section>
          {missing && (
            <Feedback error="当前领域未找到该语料版本，请从列表重新选择。" />
          )}
          {current && (
            <Inspector
              key={current.id + active}
              file={current}
              initial={active}
              unit={active === initial ? unit : undefined}
              catalog={catalog}
              domain={domain}
              scope={scope}
              library={library}
              edit={edit}
              revision={revision}
            />
          )}
        </div>
      )}
      {form && (
        <FileDialog
          mode={form}
          file={current}
          root={root}
          close={() => edit(undefined)}
          saved={(v, message, a) => {
            edit(undefined);
            reset(a);
            select(v);
            refresh();
            notify(message);
          }}
        />
      )}
    </>
  );
}
