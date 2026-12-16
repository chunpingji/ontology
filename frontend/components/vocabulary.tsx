"use client";
import { useState } from "react";
import { Check, Upload, FolderOpen } from "lucide-react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogTitle } from "./ui/dialog";
import { Feedback, Pager, SearchBox, usePages, Quote } from "./shared";
import {
  go,
  useData,
  params,
  post,
  stamp,
  message,
  type Library,
  type Notify,
  type Paged,
  type Catalog,
} from "@/lib/api";
import type { StandardSource, CorpusVersion } from "./corpus";

type Edition = {
  id: string;
  number: number;
  created: string;
  entry_count: number;
  digest: string;
  source_name: string | null;
  source_digest: string | null;
  origin: { source: string; release?: string; actor?: string; file?: string };
};
type Lexicon = {
  id: string;
  name: string;
  description: string;
  layer: string;
  parser: { format: string; category?: string; code_prefix?: string } | null;
  library: string | null;
  edition: string;
  number: number;
  entry_count: number;
  enabled: boolean;
  suppress: boolean;
  revision: number;
  versions: Edition[];
};
export type Lexicons = {
  items: Lexicon[];
  published: number;
  version: string;
  proposals: number;
};
type Entry = [string, string, string, string, string];
type ImportTarget = "project" | "platform" | Lexicon;
type Preview = {
  token: string;
  total: number;
  sample: Entry[];
} & (
  | { existing: number | null }
  | { counts: Record<string, number>; issues: { kind: string; term: string }[] }
);
type Origin = {
  version: string;
  unit: string;
  quote: string;
  location: string;
  source: string;
  start: number;
  end: number;
};
type Suggestion = {
  id: string;
  term: string;
  category: string;
  evidence: Origin;
  model: string;
  actor: string;
  reviewed: string;
  edition: string;
};
type Props = {
  library: Library;
  initial: string;
  version: string;
  catalog: Catalog;
  team: string;
  revision: number;
  refresh: () => void;
  notify: Notify;
};
type Actions = { root: string; refresh: () => void; notify: Notify };
const layerNames: Record<string, string> = {
  platform: "平台基础词表",
  standard: "标准术语",
  project: "项目层",
};
const kinds: Record<string, string> = {
  added: "新增",
  changed: "更新",
  removed: "移除",
  duplicate: "重复",
  conflict: "属性冲突",
  published: "命中已发布",
  overlap: "与基础词表重合",
};
const num = (n: number) => n.toLocaleString("zh-CN");
function Entries({ rows }: { rows: Entry[] }) {
  return (
    <div className="table-scroll vocab-table">
      <table>
        <thead>
          <tr>
            <th>写法</th>
            <th>分类</th>
            <th>编码</th>
            <th>首选名</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([term, cat, pos, code, pref], i) => (
            <tr key={i}>
              <td>
                <strong>{term}</strong> {pos && <small>{pos}</small>}
              </td>
              <td>{cat || "—"}</td>
              <td>
                <code>{code || "—"}</code>
              </td>
              <td>{pref || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ImportDialog({
  root,
  target,
  refresh,
  notify,
  close,
}: Actions & { target: ImportTarget; close: () => void }) {
  const [preview, show] = useState<Preview>(),
    [busy, wait] = useState(false),
    [error, problem] = useState("");
  const project = target === "project";
  const path = root + (project ? "/import" : "/platform");
  const checks = preview && "counts" in preview ? preview : null;
  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    if (typeof target !== "string") form.append("key", target.id);
    wait(true);
    problem("");
    try {
      if (!preview) {
        show(await post<Preview>(path, form));
        return;
      }
      form.append("token", preview.token);
      const v = await post<{ unchanged: boolean; key?: string; edition: string }>(
        path,
        form,
      );
      refresh();
      close();
      if (v.key) go("lexicons", v.key, v.edition);
      notify(
        v.unchanged
          ? "词表内容没有变化"
          : project
            ? "已保存项目扩展词表"
            : "已保存共享词表。请核对版本并保存本领域的启用设置。",
      );
    } catch (e) {
      problem(message(e));
      show(undefined);
    } finally {
      wait(false);
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v && !busy) close();
      }}
    >
      <DialogContent
        className="concept-dialog vocab-dialog"
        aria-describedby={undefined}
      >
        <DialogTitle>
          {project
            ? "导入项目词表"
            : target === "platform"
              ? "新增平台词表"
              : "导入新版 · " + target.name}
        </DialogTitle>
        <form
          className="editor"
          onSubmit={submit}
          onChange={() => {
            show(undefined);
            problem("");
          }}
        >
          {project ? (
            <p>仅更新当前词库的项目扩展词表。首次导入后默认启用分词保护。</p>
          ) : (
            <>
              <p>
                原件和完整版本对所有领域可见。
                {target === "platform"
                  ? "新建后默认关闭，需在目标领域启用。"
                  : "各领域仍沿用原有设置。"}
              </p>
              {target === "platform" && (
                <label>
                  词表名称
                  <Input name="title" required maxLength={160} disabled={busy} />
                </label>
              )}
              <label>
                原件来源
                <Input name="source" required maxLength={400} disabled={busy} />
              </label>
            </>
          )}
          <label>
            UTF-8 词表
            <Input
              type="file"
              name="file"
              required
              accept=".txt,.tsv,.csv"
              disabled={busy}
            />
          </label>
          <small>
            TXT 每行一个写法。CSV、TSV
            可使用表头“写法、分类、编码、首选名、词性”，词性可填 NOUN 或留空。
          </small>
          {typeof target !== "string" && target.parser?.format === "terms" && (
            <small>
              此词表的 TXT 写法归入“{target.parser.category}”。
              {target.parser.code_prefix
                ? `以“${target.parser.code_prefix}”开头的行标记分组编码，组内首条写法为首选名。`
                : "第二列可填词频或 NOUN。"}
            </small>
          )}
          {project && (
            <label>
              更新方式
              <select name="mode" disabled={busy}>
                <option value="append">追加 · 保留已收录写法</option>
                <option value="replace">替换 · 文件以外的写法从新版本移除</option>
              </select>
            </label>
          )}
          {preview && (
            <>
              <strong>预览 · 共 {num(preview.total)} 条写法</strong>
              {"existing" in preview && preview.existing && (
                <small>内容与 v{preview.existing} 相同，确认后将打开已有版本。</small>
              )}
              <Entries rows={preview.sample} />
            </>
          )}
          {checks && (
            <>
              <div className="vocab-info">
                {Object.entries(kinds).map(([k, v]) => (
                  <span key={k}>
                    {v} {checks.counts[k] || 0}
                  </span>
                ))}
              </div>
              {!!checks.issues.length && (
                <details open={!!checks.counts.conflict}>
                  <summary>检查结果 · 最多显示 50 条</summary>
                  {checks.issues.map((r, i) => (
                    <p key={i}>
                      {kinds[r.kind]}　{r.term}
                    </p>
                  ))}
                </details>
              )}
              {!!checks.counts.conflict && (
                <Feedback error="同一写法存在不同属性。请修正冲突，或选择替换后重新预览。" />
              )}
              <small>
                重复行自动合并。命中已发布概念的写法仍会从发现候选中排除。
              </small>
            </>
          )}
          {error && <Feedback error={error} />}
          <div className="actions">
            <Button
              type="button"
              disabled={busy}
              variant="outline"
              onClick={close}
            >
              取消
            </Button>
            <Button type="submit" disabled={busy || !!checks?.counts.conflict}>
              {busy
                ? "处理中…"
                : preview
                  ? "确认导入"
                  : project
                    ? "预览并检查冲突"
                    : "预览完整版本"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Dictionary({
  root,
  library,
  item,
  version,
  upload,
  notify,
  refresh,
}: Actions & {
  library: Library;
  item: Lexicon;
  version: string;
  upload: () => void;
}) {
  const [q, search] = useState(""),
    [selected, select] = useState(
      item.versions.some((r) => r.id === version) ? version : item.edition,
    ),
    [enabled, toggle] = useState(item.enabled),
    [suppress, exclude] = useState(item.suppress);
  const [error, problem] = useState(""),
    [busy, wait] = useState(false);
  const pages = usePages(10);
  const v = item.versions.find((r) => r.id === selected)!;
  const path = root + "/" + item.id;
  const rows = useData<Paged<Entry>>(
    path +
      "/entries?" +
      params({ q, edition: v.id, page: pages.page, page_size: pages.size }),
  );
  const dirty =
    selected !== item.edition ||
    enabled !== item.enabled ||
    suppress !== item.suppress;
  async function save() {
    wait(true);
    problem("");
    try {
      await post(path + "/settings", {
        edition: selected,
        enabled,
        suppress,
        revision: item.revision,
      });
      refresh();
      if (version && selected !== version) go("lexicons", item.id);
      notify("设置已保存，后续发现任务将使用新配置");
    } catch (e) {
      problem(message(e));
    } finally {
      wait(false);
    }
  }
  return (
    <section className="vocab-detail" aria-label="词表详情">
      <div className="vocab-title">
        <div>
          <h2>{item.name}</h2>
          <p>
            {item.description} · {num(v.entry_count)} 条写法
          </p>
        </div>
        {item.layer === "standard" ? (
          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              go("corpus", library.domain, "standards", item.id.slice(4))
            }
          >
            查看标准原件
          </Button>
        ) : (
          !item.library && (
            <Button variant="outline" size="sm" disabled={busy} onClick={upload}>
              <Upload />
              导入新版
            </Button>
          )
        )}
      </div>
      <div className="vocab-settings">
        <div className="vocab-info">
          <select
            aria-label="词表版本"
            value={selected}
            onChange={(e) => {
              select(e.target.value);
              pages.reset();
            }}
          >
            {item.versions.map((r) => (
              <option value={r.id} key={r.id}>
                v{r.number}{" "}
                {r.origin.release || r.origin.file || r.origin.source}{" "}
                {r.id === item.edition ? " · 当前" : ""}
              </option>
            ))}
          </select>
          <label className="check-line">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => toggle(e.target.checked)}
            />
            分词保护
          </label>
          <label className="check-line">
            <input
              type="checkbox"
              disabled={!enabled}
              checked={enabled && suppress}
              onChange={(e) => exclude(e.target.checked)}
            />
            从候选中排除
          </label>
          <Button size="sm" disabled={busy || !dirty} onClick={save}>
            <Check />
            保存设置
          </Button>
        </div>
        <small>
          {item.library ? "仅影响当前项目" : "本领域内所有词库共享设置"}
          ，仅新任务生效。排除只针对完整写法，仍可发现组合术语。
        </small>
        {v.origin.release && <small>资料版本 · {v.origin.release}</small>}
        {v.source_name && (
          <small>
            <a
              href={`/api${path}/editions/${v.id}/source`}
              download
              title={v.source_digest || undefined}
            >
              下载导入原件 · {v.source_name}
            </a>
          </small>
        )}
        {v.entry_count >= 100000 && (
          <small>
            这份词表写法较多，启用后首次加载会增加耗时和内存占用。
          </small>
        )}
        {error && <Feedback error={error} />}
      </div>
      <div className="toolbar">
        <SearchBox
          hint="搜索写法、分类或编码"
          value={q}
          onChange={(s) => {
            search(s);
            pages.reset();
          }}
        />
        <small title={v.digest}>
          {v.origin.actor || v.origin.source} · {stamp(v.created)} ·{" "}
          {v.digest.slice(0, 8)}
        </small>
      </div>
      {!rows.data ? (
        <Feedback error={rows.error} />
      ) : rows.data.total ? (
        <>
          <Entries rows={rows.data.items} />
          <Pager pages={pages} data={rows.data} label="写法分页" />
        </>
      ) : (
        <Feedback text="没有找到匹配写法" />
      )}
    </section>
  );
}

function Review({
  root,
  library,
  catalog,
  version,
  team,
  revision,
  refresh,
  notify,
}: Props & Actions) {
  const [stage, setStage] = useState("pending"),
    [selected, select] = useState<string[]>([]),
    [expert, assign] = useState(""),
    [busy, wait] = useState(false),
    [error, problem] = useState(""),
    [info, report] = useState("");
  const [source, pick] = useState(version),
    [start, begin] = useState(1),
    [offset, move] = useState(0),
    [count, limit] = useState(10);
  const pages = usePages(10);
  const pending = stage === "pending";
  const { data, error: failure } = useData<Paged<Suggestion>>(
    root +
      "/proposals?" +
      params({ status: stage, page: pages.page, page_size: pages.size }),
    revision,
  );
  const standard = useData<StandardSource[]>("/standards", revision);
  const documents = useData<{
    items: { archived: number; versions: CorpusVersion[] }[];
  }>("/domains/" + library.domain + "/corpus", revision);
  const experts = catalog.members.filter(
    (r) => r.team === team && ["专家", "领域专家"].includes(r.role),
  );
  const ids = data?.items.map((r) => r.id) || [];
  const checked = ids.length > 0 && ids.every((i) => selected.includes(i));
  async function extract() {
    wait(true);
    problem("");
    report("");
    try {
      const r = await post<{
        saved: number;
        skipped: number;
        units: number;
        next: { start: number; offset: number } | null;
      }>(root + "/extract", { version: source, start, count, offset });
      report(
        "已检查 " +
          r.units +
          " 个单元，新增 " +
          r.saved +
          " 条，跳过 " +
          r.skipped +
          " 条。" +
          (r.next ? "已定位到下一批。" : "已到原文末尾。"),
      );
      if (r.next) {
        begin(r.next.start);
        move(r.next.offset);
      }
      setStage("pending");
      select([]);
      pages.reset();
      refresh();
    } catch (e) {
      problem(message(e));
    } finally {
      wait(false);
    }
  }
  async function review(approved: boolean) {
    wait(true);
    problem("");
    try {
      const r = await post<{ count: number }>(root + "/proposals/review", {
        ids: selected,
        expert,
        action: approved ? "approved" : "rejected",
      });
      select([]);
      pages.reset();
      refresh();
      notify(r.count + (approved ? " 条写法已收入项目词表" : " 条建议已驳回"));
    } catch (e) {
      problem(message(e));
    } finally {
      wait(false);
    }
  }
  return (
    <div className="split vocab-split">
      <section aria-label="AI 术语提取" className="vocab-ai editor">
        <h3>AI 提取术语</h3>
        <label>
          语料版本
          <select
            disabled={busy}
            value={source}
            onChange={(e) => {
              pick(e.target.value);
              begin(1);
              move(0);
              report("");
            }}
          >
            <option value="">请选择原文</option>
            <optgroup label="标准语料">
              {standard.data?.flatMap((s) =>
                s.versions.map((v) => (
                  <option key={v.id} value={v.id}>
                    {s.name} · {v.release} · {v.units} 单元
                  </option>
                )),
              )}
            </optgroup>
            <optgroup label="领域语料">
              {documents.data?.items
                .filter((d) => !d.archived)
                .flatMap((d) =>
                  d.versions
                    .filter((v) => !v.error)
                    .map((v) => (
                      <option value={v.id} key={v.id}>
                        {v.title} · v{v.number} · {v.unit_count} 单元
                      </option>
                    )),
                )}
            </optgroup>
          </select>
        </label>
        <div className="vocab-range">
          <label>
            起始单元
            <Input
              disabled={busy}
              type="number"
              value={start}
              min={1}
              onChange={(e) => {
                begin(+e.target.value);
                move(0);
              }}
            />
          </label>
          <label>
            每批单元
            <Input
              disabled={busy}
              type="number"
              value={count}
              min={1}
              max={50}
              onChange={(e) => limit(+e.target.value)}
            />
          </label>
        </div>
        {offset > 0 && <small>从第 {offset + 1} 个字符继续</small>}
        <p>
          每批最多 9,000
          字，按可检索单元的顺序提取。只有通过专家审核的写法才会进入项目扩展词表。
        </p>
        <Button
          disabled={!source || busy || count < 1 || count > 50 || start < 1}
          onClick={extract}
        >
          {busy ? "处理中…" : "提取并送审"}
        </Button>
        {info && <p role="status">{info}</p>}
        {(documents.error || standard.error) && (
          <Feedback error={documents.error || standard.error} />
        )}
      </section>
      <section className="vocab-detail" aria-label="专家审核">
        <nav className="subtabs">
          {[
            ["pending", "待审核"],
            ["approved", "已通过"],
            ["rejected", "已驳回"],
          ].map(([k, t]) => (
            <button
              key={k}
              disabled={busy}
              aria-pressed={k === stage}
              onClick={() => {
                setStage(k);
                select([]);
                pages.reset();
                problem("");
              }}
            >
              {t}
            </button>
          ))}
        </nav>
        {error && <Feedback error={error} />}
        {pending && !!data?.total && (
          <div className="vocab-info">
            <label className="check-line">
              <input
                type="checkbox"
                disabled={busy}
                checked={checked}
                onChange={() =>
                  select(
                    checked
                      ? selected.filter((i) => !ids.includes(i))
                      : [...new Set([...selected, ...ids])],
                  )
                }
              />
              本页全选
            </label>
            <span>已选 {selected.length}</span>
            <select
              aria-label="审核专家"
              value={expert}
              onChange={(e) => assign(e.target.value)}
            >
              <option value="">选择团队专家</option>
              {experts.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
            </select>
            <Button
              size="sm"
              disabled={
                busy || !expert || !selected.length || selected.length > 100
              }
              onClick={() => review(true)}
            >
              批量通过
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={
                busy || !expert || !selected.length || selected.length > 100
              }
              onClick={() => review(false)}
            >
              批量驳回
            </Button>
            {!!selected.length && (
              <button className="text-link" onClick={() => select([])}>
                清空选择
              </button>
            )}
          </div>
        )}
        {selected.length > 100 && <Feedback error="单次最多审核 100 条建议" />}
        {!data ? (
          <Feedback error={failure} />
        ) : !data.total ? (
          <Feedback
            text={
              pending
                ? "暂无待审核建议。请选择原文并提取术语。"
                : "暂无审核记录"
            }
          />
        ) : (
          <>
            {data.items.map((r) => {
              const e = r.evidence,
                i = e.quote.indexOf(r.term);
              return (
                <article key={r.id} className="vocab-suggestion">
                  <label className="check-line">
                    {pending && (
                      <input
                        type="checkbox"
                        disabled={busy}
                        checked={selected.includes(r.id)}
                        onChange={(evt) =>
                          select(
                            evt.target.checked
                              ? [...selected, r.id]
                              : selected.filter((id) => id !== r.id),
                          )
                        }
                      />
                    )}
                    <strong>{r.term}</strong>
                    <small>{r.category}</small>
                  </label>
                  <Quote
                    text={e.quote}
                    start={Array.from(e.quote.slice(0, i)).length}
                    end={Array.from(e.quote.slice(0, i + r.term.length)).length}
                  />
                  <small>
                    <a
                      href={
                        e.version.startsWith("SV-")
                          ? "/api/standards/" + e.version + "/source"
                          : "#corpus/" +
                            library.domain +
                            "/" +
                            e.version +
                            "/" +
                            e.unit
                      }
                    >
                      {e.source}
                    </a>{" "}
                    · {e.location} · [{e.start}, {e.end}) · {r.model}
                  </small>
                  {!pending && (
                    <small>
                      　{r.actor} · {stamp(r.reviewed)}
                    </small>
                  )}
                </article>
              );
            })}
            <Pager pages={pages} data={data} label="专家审核分页" />
          </>
        )}
      </section>
    </div>
  );
}

export function Vocabulary(props: Props) {
  const { library, revision, initial, refresh, notify } = props;
  const root = "/libraries/" + library.id + "/lexicons";
  const { data, error } = useData<Lexicons>(root, revision);
  const [upload, setUpload] = useState<ImportTarget>();
  if (!data) return <Feedback error={error} />;
  const active =
    data.items.find((r) => r.id === initial) ||
    data.items.find((r) => r.enabled) ||
    data.items[0];
  const review = initial === "review";
  return (
    <>
      <div className="vocab-title vocab-tools">
        <nav className="subtabs" aria-label="专业词表功能">
          <button aria-pressed={!review} onClick={() => go("lexicons")}>
            词表配置{" "}
            <small>{data.items.filter((i) => i.enabled).length} 已启用</small>
          </button>
          <button
            aria-pressed={review}
            onClick={() => go("lexicons", "review")}
          >
            提取与审核 <small>{data.proposals} 待审</small>
          </button>
        </nav>
        <div className="actions">
          <Button
            variant="outline"
            size="sm"
            onClick={() => go("corpus", library.domain, "standards")}
          >
            <FolderOpen />
            标准语料
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setUpload("platform")}
          >
            <Upload />
            新增平台词表
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setUpload("project")}
          >
            <Upload />
            导入项目词表
          </Button>
        </div>
      </div>
      {review ? (
        <Review {...props} root={root} />
      ) : (
        <div className="split vocab-split">
          <section className="vocab-nav" aria-label="分层词表">
            {Object.entries(layerNames).map(([key, label]) => {
              const group = data.items.filter((r) => r.layer === key);
              return group.length ? (
                <div key={key}>
                  <h3>{label}</h3>
                  {group.map((i) => (
                    <button
                      aria-pressed={i.id === active.id}
                      key={i.id}
                      onClick={() => go("lexicons", i.id)}
                    >
                      <span>
                        <strong>{i.name}</strong>
                        <small>
                          v{i.number} · {num(i.entry_count)} 条写法
                        </small>
                      </span>
                      <span className={i.enabled ? "vocab-on" : ""}>
                        {i.enabled
                          ? i.suppress
                            ? "保护并排除"
                            : "已保护"
                          : "未启用"}
                      </span>
                    </button>
                  ))}
                </div>
              ) : null;
            })}
            <h3>已发布概念</h3>
            <button onClick={() => go("concepts")}>
              <span>
                <strong>
                  {data.version} · {data.published} 个概念
                </strong>
                <small>规范名、英文名及其他写法</small>
              </span>
              <span className="vocab-on">保护并排除</span>
            </button>
          </section>
          {active ? (
            <Dictionary
              key={active.id + active.revision + active.edition}
              item={active}
              version={props.version}
              upload={() => setUpload(active)}
              {...{ root, library, refresh, notify }}
            />
          ) : (
            <Feedback text="暂无专业词表。可以新增平台词表，或为当前词库导入项目词表。" />
          )}
        </div>
      )}
      {upload && (
        <ImportDialog
          {...{ root, refresh, notify }}
          target={upload}
          close={() => setUpload(undefined)}
        />
      )}
    </>
  );
}
