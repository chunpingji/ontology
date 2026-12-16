# 病原与病理状态的实例图谱抽取测试

2026 年 12 月 15 日，对《3.0-立题目的与依据-20250925.docx》运行本机 Qwen4，开启 Thinking，推理强度设为 `xhigh`。**得到 26 个节点和 45 条候选关系，其中 20 条有同句因果依据，25 条由前后句展开。指定的 8 条全部落在展开层。** 这 8 条共享一个群体陈述，不能视为 8 份独立的病原学证据。

[打开交互图谱](index.html) · [查看全部三元组](triples.csv) · [读取节点、边和原文证据](graph.json) · [查看统计](summary.json)

## 八条样例的原文依据

`3.1.1 疾病情况` 的 P35 开头写道

> 肠道寄生虫病是猫多发的疾病之一，主要病原包括蛔虫、绦虫、钩虫、球虫、吸虫等。肠道寄生虫主要导致动物出现食欲下降、精神差、营养不良、腹泻、便血等症状，而钩虫和吸虫还会吸附在肠壁，吸食动物血液，导致动物出现严重的贫血，甚至导致死亡。

第一句的病原名单位于 P35 的 `[0,38)` 这段文字中。第二句前半段 `[38,73)` 的主语是“肠道寄生虫”，原文谓词“导致”位于 `[45,47)`，限定词是“主要”。模型分两次返回这 5 个成员和 5 个症状，程序核对并列范围后生成 25 条待核候选。下表给出样例的关系编号，点击图谱里的连线可以回看两段证据。

| 病原 → 引起病理状态 | 食欲下降 | 精神差 | 营养不良 | 腹泻 |
|---|---|---|---|---|
| 吸虫 | E12 | E18 | E24 | E30 |
| 蛔虫 | E08 | E14 | E20 | E26 |

同一名单还能展开到“便血”。转折后的“严重的贫血”和“死亡”只分配给原文明示的钩虫、吸虫。严重程度和“甚至”随原句保留。吸虫在名单和转折后各出现一次，展开关系引用第一次出现，直述关系引用第二次出现。

## 生效本体与系统核验

数据库以只读方式打开。原件 SHA-256 与工作台文档 `F-932f3d95f7684a6b` 一致，语料版本为 `CV-972221137311439a`。领域为兽药研发与注册，研发术语库版本为 `v1.2.2`。本次读取了 18 个生效类，类修订号为 108，本体整体发布至 v2。下表的标识和定义来自[本次快照](xhigh/snapshot.json)。

| 角色 | 生效资源 | ID |
|---|---|---|
| 主语类 | 病原/感染对象 | `ST-2c93fa4d1f0d48f9` |
| 对象属性 | 引起病理状态 | `PR-efff4887f9554651`，谓词修订 1 |
| 宾语类 | 疾病/病理概念 | `ST-6d4eb70fe5954f5a` |

这批实体中，只有“吸虫”已有匹配的生效类映射。其余词库名称不能单凭名称匹配获得生效类型。例如“蛔虫”的词库类型是“寄生虫与寄生虫病”，“食欲下降”的词库类型是“临床表现与病理”，这两个类型目前待审核。使用工作台 `open_relations.map_predicate` 独立复核时，**45 条的 `mapping_status` 均为 `needs_review`**。模型建议的类型只用于构建候选图。结果没有写回数据库、历史任务或正式本体。

## OpenAI 兼容的结构化输出规格

本次调用本机 `http://127.0.0.1:8082/v1/chat/completions`，模型为 `qwen4-35b-a3b-ud-q4_k_xl`。OpenAI Chat Completions 协议负责约束输出结构。两次请求都使用 `response_format.type = "json_schema"`、`strict = true`，对象的字段全部必填，且禁止额外字段。客户端再次按 Schema 校验。模型服务接收的参数包括

```json
{
  "temperature": 0,
  "max_tokens": 8192,
  "reasoning_effort": "xhigh",
  "chat_template_kwargs": {
    "enable_thinking": true,
    "reasoning_effort": "xhigh"
  }
}
```

### 第一步　提取同一处谓词支配的事件

[完整请求](event.request.json) · [response_format 规格](response_format.json) · [提示词](prompt.txt) · [P35 实际回答](event.answer.json)

全文先匹配已发布的表达“引起、导致、诱发、引起病理状态、causes、induces”。每次请求只处理一处命中，输入 `left`、`trigger` 和 `right`。分句时保留顿号，限制宾语到下一分句之前，遇到明确转折或新主语则重置主语范围。模型返回 `relations` 数组，没有合规关系时返回空数组。

| 字段 | 规格与用途 |
|---|---|
| `subject_type` | 固定枚举“病原/感染对象” |
| `subjects` | 左侧原文连续字符串数组，按并列主语拆分，保留统称 |
| `predicate` | 固定枚举“引起病理状态”。原始谓词由程序按命中位置保存 |
| `object_type` | 固定枚举“疾病/病理概念” |
| `objects` | 右侧原文连续字符串数组，仅含该次因果直接涉及的结果 |
| `qualifiers` | 原文范围、宿主、程度、条件或行为限定，缺省为 `[]` |

同组主宾语共享同一处谓词。程序逐字定位、分拆主宾、保留限定语，按每一对生成 `basis=direct`。原文直述包含同句内主语明确的并列和省略。对照实验中，模型曾把前一个“导致”对应的“贫血”错接到后一个“导致”，即使通过了 JSON 校验也会因右侧找不到原词而被剔除。

### 第二步　核对同一段内的成员名单

[完整请求](members.request.json) · [response_format 规格](member_format.json) · [提示词](member_prompt.txt) · [P35 实际回答](members.answer.json)

单一群体主语与前句列举相符时，单独请求 `group` 与 `previous` 的成员对应关系，模型只输出 `members` 数组。程序核验前句群体、完整名单、顺序、原词和局部范围，禁止向有些、部分、仅等受限主语作全体展开。样例只参与结果比对，未提供给模型。

模型给出的两个数组由程序组合成 `basis=expanded` 边，每条边通过 `derived_from` 指向同一症状的群体直述边。这样可以单独使用直述层，避免将成员展开当成文献逐项论证的因果关系。

### 最终实例图谱

| 集合 | 如何读取 |
|---|---|
| `nodes` | `id` 和 `name` 标识文档实体。`class_id` 为建议类，`concept` 为唯一匹配的词库概念，`active_type_id` 为系统实际生效类型 |
| `edges` | `source`、`target` 引用节点，`predicate_id` 引用本体谓词。`subject`、`predicate`、`object` 可以直接读取三元组。`basis`、`derived_from`、`mapping_status` 和 `review_status` 保留证据及审核边界 |
| `evidence` | 用边上的 `evidence` 键定位片段。`previous` 保存成员句，`clause` 保存当前因果分句，`trigger` 和 `qualifiers` 记录原文词及坐标。`subject_span`、`object_span` 在边上 |

坐标从工作台段落或单元格文本的第 0 个字符起算，包含起点、排除终点。P33 和 P35 是系统段落编号。展开边的主语来自前句，本句中的群体主语可通过 `derived_from` 找到。

## 实测与对照

同一 DOCX 共 388 个单元，含 134 个非空段落、253 个非空表格单元和 1 个页眉。6 个单元内共有 16 处已发布表达。Qwen4 分别处理 16 处原文，并额外调用一次成员核对。10 处产生直述边，另 6 处返回空数组。P35 最后一句以疾病名“心丝虫病”为主语，未从病名截取病原。表格药理作用及给药量引起的毒性也未转成病原致病关系。只覆盖已发布的表达，未测量全文所有因果表述的召回率。

| 运行方式 | 原文关系¹ | 成员展开 | 8 条样例命中 | 作用范围错配剔除数 | 模型请求耗时 |
|---|---:|---:|---:|---:|---:|
| 工作台本体引导 | 0 | 0 | 0 | — | — |
| 工作台开放抽取 | 3 | 0 | 0 | — | — |
| Qwen4 关闭 Thinking，A | 20 | 25 | 8 | 3 | 34.42 秒 |
| Qwen4 关闭 Thinking，B | 19 | 25 | 8 | 3 | 33.84 秒 |
| **Qwen4 Thinking xhigh** | **20** | **25** | **8** | **0** | **151.69 秒** |

¹ 工作台两行统计命中本体已发布谓词表达的原始断言。开放抽取共得到 43 条各类关系，其中命中本次表达的 3 条为心丝虫引起肺动脉高压、心丝虫引起血栓、幼虫引起肺部感染，均待核。两种工作台模式均未调用 Qwen4。

`xhigh` 的 17 次调用全部正常结束且没有重试。服务端报告输入 11,563 tokens、输出 5,545 tokens，其中推理 5,021 tokens。每次的推理 token 数均大于零。对照 A 和 B 的输出上限为 1,024 tokens，`xhigh` 为 8,192，三轮都没有截断。关闭 Thinking 的 B 轮漏掉了“幼虫 → 肺部感染”。本次结果只来自 `xhigh`。样例命中说明程序能生成指定候选，不能据此估计因果准确率或推理强度的普遍效果。

[工作台对照](xhigh/baseline.json) · [模型调用统计](xhigh/requests.jsonl) · [结构化回答](xhigh/answers.jsonl) · [对照 A](run-a/answers.jsonl) · [对照 B](run-b/answers.jsonl)

## 复现方式

在项目根目录用以下命令离线复核，读取文档和归档，不调用模型。

```powershell
.venv\Scripts\python.exe -B -m unittest experiments.micrograph.test_micrograph
```

如需在同一工作台重新实测，选择尚不存在的归档目录。该实验默认开启 Thinking 和 `xhigh`，工作台其他入口的模型配置保持原样。

```powershell
.venv\Scripts\python.exe -B -m experiments.micrograph.extract outputs/micrograph-new/xhigh --effort xhigh
.venv\Scripts\python.exe -B -m experiments.micrograph.build outputs/micrograph-new outputs/micrograph-new/xhigh
```
