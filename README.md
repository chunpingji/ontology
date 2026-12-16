# 中英文专业术语发现

开发和评审涉及词库、本体或文档图谱的功能时，请遵循[架构守护](架构守护.md)中的资源边界、证据要求和验收清单。业务流程见[产品定义](产品定义.md)。

## 启动术语工作台

工作台由 Next.js、shadcn/ui 前端和 Python FastAPI 后端组成。后端把文档、原文坐标、任务、草稿和不可变版本快照存入 SQLite。同一实例重启后可继续查看或续跑。默认使用本机共享工作区，租户和团队用于组织成员。服务绑定回环地址。面向多租户部署时，需增加身份认证和租户访问控制。

在项目根目录启动后端。已有的 `.venv` 包含 Python 3.10 和中英文 spaCy 模型。若新建环境，先使用 Python 3.10 创建虚拟环境并执行下面两条模型下载命令。

```powershell
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
# 仅新环境需要安装模型
.\.venv\Scripts\python.exe -m spacy download zh_core_web_sm
.\.venv\Scripts\python.exe -m spacy download en_core_web_sm
.\.venv\Scripts\python.exe -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

在另一个终端启动前端。可以使用 Node.js 22.13 以上或 Node.js 24。

```powershell
cd frontend
npm ci
npm run dev -- --hostname 127.0.0.1 --port 3010
```

打开工作台或交互式 API 文档。生产构建使用 `npm run build`，然后运行 `npm start -- --hostname 127.0.0.1 --port 3010`。前端通过同源 `/api` 转发请求。要更换后端地址，在启动开发服务或生产构建前设置 `WORKBENCH_API_URL`。[工作台](http://127.0.0.1:3010) · [API 文档](http://127.0.0.1:8000/docs)

首次运行会建立 `.workbench/workbench.sqlite3`，可用 `WORKBENCH_DB` 指定其他路径。研发术语库附带可回查原文的历史候选和概念示例。上传 UTF-8 TXT 或 DOCX 后可在任务列表查看逐文档结果，失败任务支持按原快照续跑。词库候选可收录至草稿、发布、比较及导出 JSONL。图谱任务从选定快照抽取实体和有方向的关系，可回查段落或表格单元并导出 JSON。

概念索引支持按写法和语言查词。通过 `GET /api/libraries/research/concepts?q=PK&language=en&exact=true&version=v1.2.0` 可查到“PK”的两个义项。点击一条写法即可查看其所属概念、文本高亮、可放大的原图和出处。最新版本或版本记录中的草稿可补充原文摘录及 PNG、JPEG、WebP 原图，并记录文献题名、版本、页码或图号。发布后可按词库版本回看这些证据。

### 候选审校、概念草稿与版本发布

在“候选审校”中按队列筛选，勾选多页候选后点击“批量处理”。可以统一指定操作，或逐条调整结论、目标概念、规范名、定义和类型。切换队列或搜索条件会清空勾选。人工批量提交先预览再确认，任一条发生冲突时整批回滚。AI 审校所选候选时按顺序逐条提交，失败前已保存的结果仍然有效。

| 入口 | 操作与结果 |
|---|---|
| 发现任务 → 查看审校 | 按任务定位原文。同一词库、文档、单元、字符区间的候选共享处理结果 |
| 待审校、保留待核 | 新建、归入、待核或排除。再次待核时补充说明 |
| 已收录草稿 | 纠正归属、移至独立概念、退回待核或排除。仅移动该处贡献的证据，保留其他来源 |
| 已排除 | 恢复至待审校，原排除记录保留 |
| 已发布、有更正草稿 | 创建、调整或取消更正。发布包含该更正的草稿后，新归属才生效 |
| 概念草稿 | 编辑、补证据、单条发布、批量发布或整库发布。撤回新增草稿或放弃修改时，关联的新收录候选退回待核。跨概念的更正需一并撤回或先取消 |
| 版本记录 | 预览整库发布，或进入“管理草稿”选择要发布的概念。可按版本回查候选归属、概念快照及原文证据 |

在“概念草稿”中，点击概念名称后可在详情区选择“单条发布”。勾选一条或多条后可点击“批量发布”，支持跨页勾选和全选本页。切换筛选条件或搜索会清空勾选。“预览整库发布”始终包含当前词库的全部草稿，不受筛选和勾选影响。

发布前请核对概念差异、候选归属、原文证据和保留的草稿数量。跨概念更正需要同时发布原概念和目标概念。若选择不完整，点击“加入关联草稿并重新预览”后再确认，或返回候选审校取消更正。每次确认只生成一个新版本，未选草稿和更正保留，历史版本不变。

候选详情的审校历史保留原 AI 报告与后续人工事件。单机版可选择团队成员或沿用“本地审校人”，该名称用于记录操作，未做登录身份认证。升级时保留已有 AI 报告并登记当前发布版的候选归属。历史上未记录的人工动作和早期版本归属无法补录。来源不明的写法和共享图片保留原处，并在纠正预览中提示核对。

下表中的接口相对于 `/api/libraries/{lib}`。预览不会保存变更。提交时保留原请求内容并带回 `base`、`token`。相同提交重试返回原结果，遇到 409 时刷新并重新核对。升级时请同步更新前后端，避免旧服务直接写入同一数据库。

| 接口 | 用途 |
|---|---|
| `GET /candidates` | 可按 `task`、`candidate`、`concept`、`status`、`q` 查询，`status=correction` 筛选有更正草稿的已发布候选 |
| `GET /candidates/{id}/history` | 逐条查询前后归属、修订号、来源、操作人、时间、说明、版本及 AI 报告 |
| `GET /concepts?working=1` | 搜索当前发布版叠加草稿后的概念，默认概念查询仍读取发布快照 |
| `POST /candidates/batch/preview`、`POST /candidates/batch` | 传 `actor`、可选 `note`、`items`。每项带 `id`、`revision` 及 `action`，支持 `new`、`alias`、`hold`、`exclude`、`restore`、`cancel`。归入概念时指定 `concept_id` |
| `GET /drafts`、`POST /drafts/discard/preview`、`POST /drafts/discard` | 查看草稿差异和关联候选，撤回时传 `ids`、`actor` 和可选 `note` |
| `GET /publish/preview`、`POST /publish/preview` | GET 省略 `ids` 预览整库，也可重复传入 `ids`。POST 传非空、无重复的概念 ID 列表，如 `{"ids":["C-0018","C-0107"]}`。返回差异、保留草稿数 `remaining`、缺少的关联草稿 `required` 和阻断项 `blockers` |
| `POST /publish` | 提交 `base`、`token`、`actor` 和可选 `note`。单条或批量发布须带与预览相同的 `ids`，整库发布省略 `ids`。若有阻断项或范围变化，需解决问题后重新预览 |
| `GET /versions/{version}/candidates` | 查询该版生效归属及本次撤销的关联，可用 `candidate` 筛选 |

### 专业词表和标准语料

进入“词库管理 → 专业词表”。平台按领域启用基础词表，项目可以在当前词库追加或替换写法，发现任务还会加载选择的发布快照。草稿不会改变分词。兽药研发领域默认加载制药基础、兽药专项、THUOCL 医学、MeSH 药代写法和项目药学词表。人药、兽药专项可独立配置。新建领域可按名称获得初始设置，随后由领域配置决定。

- “新增平台词表”填写名称和原件来源，上传 UTF-8 TXT、TSV 或 CSV，预览后确认。共享原件和版本对所有领域可见，首次导入默认关闭。选择目标版本、勾选“分词保护”并保存设置后，本领域的新任务才会使用它。只适用于当前词库的内容请走“导入项目词表”。
- “导入新版”接收完整词表。相同内容复用已有版本，首次归档的原件保持不变。预置的 TXT 词表沿用数据库中的分类、词性和分组编码规则，也可以用带表头的 TSV 或 CSV 明确填写各列。上传新版不会切换其他领域或本领域正在使用的版本。选择已归档的版本可下载当次导入原件，项目追加时下载的是该批文件。
- “分词保护”保留完整的术语边界。“从候选中排除”只排除完整写法。已发布概念的规范名、英文名及其他写法始终保护并排除。仍可发现“给药便捷”等新组合。
- 发现任务保存词表版本和过滤选项。任务重试沿用原配置，修改设置后重新提交才会应用新版。旧任务与历史候选不会自动重写。多个版本的后台同时运行时，请在新版工作台提交和重试。
- 项目导入接受每行一词的 UTF-8 TXT，或带表头的 UTF-8 TSV、CSV。支持“写法、分类、编码、首选名、词性”，词性留空或填 NOUN。预览会列出新增、移除、重合和属性冲突。替换模式会移除未列出的项目扩展写法。可在版本选择器查看以前的版本并保存回切。
- “提取与审核”可以选择领域文档或标准资料。按可检索单元顺序每批最多读取 50 个单元、9,000 个字符。结果需能回指原文才可送审。团队专家每次最多处理 100 条。通过写入项目扩展词表，发布概念仍按原审校流程操作。
- “领域语料库 → 标准语料”独立保存原件和不可变版本，可检索、下载和追加新版本。按 SHA-256 查重。PDF 仅索引有文字层的页面，页码沿用原件。扫描件请提供 OCR 文字层。上传原件上限 128 MiB。表格、MeSH Descriptor XML、EDQM CodeSystem JSON、AGROVOC Core NT ZIP 及 SKOS RDF/XML 可生成带编码的词表。结构化标准词表默认关闭，需要时按领域启用。

#### 初始化与升级

新库按[预置词表清单](backend/data/lexicons.json)一次性导入 `lexicons/` 下可用的六份示例词表。旧库首次升级仅补入默认设置和可验证的原件。已保存的领域设置优先，未设置时沿用升级时的默认版本。文件缺失或校验不符会记录警告，历史版本仍可使用。升级完成后启动、浏览、发现任务和原件下载均从 SQLite 读取专业词表，修改本地文件不会自动创建版本。

首次缺少原件时，恢复清单中的文件后在项目根目录执行以下命令。它沿用 `WORKBENCH_DB`，可重复执行。补装只创建缺少的预置词表，并为能核对的既有版本补录原件。日常增改通过管理页面完成。

```powershell
.\.venv\Scripts\python.exe -B -m backend.lexicon_seed
```

共享词表的预览与确认使用 `POST /api/libraries/{lib}/lexicons/platform`。新建提交 `title`、`source` 和 `file`，导入新版用 `key` 指定已有词表。确认时重传相同参数并附上预览返回的 `token`。通过 `GET /api/libraries/{lib}/lexicons/{key}/editions/{edition}/source` 下载原件。未归档的版本返回 404。

标准语料单独按[标准资料清单](corpus/standards/manifest.json)安装。默认库在首次启动或本次升级时自动检查一次。自定义库或后续补装可在启动时设置 `WORKBENCH_INSTALL_REFERENCES=1`，补装完成后取消该变量。已导入的摘要会跳过。原件位于 `corpus` 和 `lexicons`。来源范围以清单和版本说明为准。公示稿和地区子集应按标注范围使用。上传或使用模型处理前请核对原件授权及模型端点的访问范围。

### 领域语料库

进入 [领域语料库](http://127.0.0.1:3010/#corpus)，选择领域并上传 UTF-8 TXT 或 DOCX。可填写分类和来源、按标题和文件名检索、预览段落和表格单元、下载指定版本。选择文件版本后，可直接提交术语发现、图谱抽取或生成语义类型。未创建词库的领域也可以先上传原文、生成类型建议。

同一领域内按 SHA-256 去重。用“上传新版本”更新同一份资料，普通上传遇到同名不同内容会独立建档。归档后已有任务及历史引用仍可回查，恢复后可用于新任务。第一次升级时，系统自动登记历史词库文档，按原件建立独立的版本正文索引，保留历史候选、审校记录和任务证据坐标。

下表路径均相对于 `/api/domains/{domain}/corpus`。版本 ID 以 `CV-` 开头。提交任务时用表单字段 `documents` 传入一个或多个版本 ID，类型生成时用 JSON 数组 `documents`。同一领域可跨词库复用版本。原有词库文档 ID 仍可在原有范围内调用。

| 方法和路径 | 用途 |
|---|---|
| `GET` 根路径 | 列出该领域的文件、归档状态和各版本信息 |
| `POST` 根路径 | 批量上传表单字段 `files`，可附 `category` 和 `source` |
| `PUT /{asset}` | 提交 `title`、`category`、`source`、`archived` 和当前 `revision` |
| `POST /{asset}/versions` | 表单上传 `file` 和当前 `revision`，可附 `note` |
| `GET /{asset}/versions/{version}/units` | 按 `q` 检索原文、段落号或表格坐标，支持 `page` 和 `page_size` |
| `GET /{asset}/versions/{version}/source` | 下载该版本原件 |
| `GET /{asset}/versions/{version}/usage` | 查询该版本的任务、候选数、语义类型和各词库当前概念证据 |

### 图谱抽取与表格证据

新建任务时，界面默认选择“混合抽取”。图谱管道 `pipeline_version=6` 沿用 `rules_version=v2`，开放分支使用 `open_ie_version=3`。抽取器结合依存分析、原文字符边界与英文复合短语规则，中文短分句必要时用 jieba 辅助校验。任务按版本固定语料、词库及启用的领域谓词配置。要使用新版处理同一份材料，可选择原语料版本和词库版本另建任务。续跑沿用原任务配置。

向 `POST /api/libraries/{lib}/tasks` 提交表单时设置 `kind=graph`。可按需指定以下选项。

| 字段 | 含义 |
|---|---|
| `extraction_mode` | `rules` 仅运行选定规则，兼容旧接口的默认值。`open` 从原句寻找谓词。`ontology` 按已发布的谓词短语引导识别。后两者都可额外传 `relations=表格属性`。`hybrid` 合并规则、本体引导和开放抽取，按同一对提及及重叠谓词位置去重。 |
| `use_lexicon` | 默认启用。关闭后跳过词库写法匹配和概念链接，保留本地识别的文档实体。 |
| `use_bindings` | 默认随词库链接启用。将已发布的概念映射附加到对应节点。关闭后保留词库本身的语义类型。 |
| `map_predicates` | 默认启用。按当前领域已发布的谓词表达和类型约束映射原文关系。本体引导模式要求至少一个可用谓词，混合模式在没有谓词时仍运行规则与开放抽取。 |

例如“产品 A 的成分中包含产品 B”，关闭全部语义辅助并选用开放抽取时，仍可获得两个文档内实体、原始谓词“包含”和原文坐标。关系图显示参与断言的节点数量，“实体提及”统计各次出现，包含重复、嵌套和未参与关系的提及。

在“图谱抽取”中打开已完成的任务。桌面端左侧显示原件，右侧显示关系图与证据。手机端可在“图谱与结果”和“文档原文”之间切换。

- 关系图使用 `react-force-graph-2d`，只绘制参与当前关系的实体。箭头从主语指向宾语，节点颜色对应语义类型。点击连线查看断言，重复点击节点可依次选择关联断言。可拖动节点、缩放、聚焦当前关系或重置布局。
- DOCX 使用 SuperDoc 只读预览。点击关系或提及可以回查原段落，蓝色、黄色和绿色分别标记主语、谓词和宾语。选中原文后点击“查找所选文字”可反查关系或提及。TXT 使用逐行预览。无法精确定位时请核对下方证据摘录。
- “表格记录”可按表头、内容或单元格坐标检索。点击证据中的坐标可分别查看行标题、列标题和取值。“实体提及”保留未参与关系的提及，“未链接”包括待消歧项。多份文档可按文件筛选。
- “抽取诊断”默认优先展示待核候选。可切换已入图、已排除或全部结果，再按原因、段落编号、谓词或原文搜索。选中候选可查看原文证据。首版提供只读诊断，待核项不会出现在关系图上。

在 `frontend` 下运行 `npm test` 和 `npm run typecheck` 检查高亮坐标与类型。SuperDoc 的 npm 包声明 AGPL-3.0 许可，分发或提供网络服务前请核对许可要求。

#### 关系规则与 JSON 字段

- 新任务的 `extraction_method` 区分 `rule`、`ontology`、`open_ie`、`table`。`raw_predicate` 保留正文原词或表头表达，`predicate` 是抽取器使用的关系标签。两者都可用于检索。`mapping_status` 为 `unmapped`、`mapped` 或 `needs_review`。明确匹配时写入 `ontology_predicate`、`ontology_predicate_name`、`mapping_language` 与 `ontology_version`。多义或类型约束不满足时，可查看 `mapping_reason`。已关联资源的节点另附 `ontology_binding`。
- `GET /api/tasks/{task}/graph` 支持用 `extraction_method`、`mapping_status` 和 `predicate` 筛选。`predicate` 可传原始表达、关系标签、规范谓词名称或 ID。添加 `download=true` 导出筛选结果。

- 正文保留嵌套提及。关系抽取检查术语边界、分句和并列宾语，记录谓词的字符区间 `[predicate_start, predicate_end)`。查看结果时请同时核对极性 `polarity` 和语气 `modality`，例如“计划”表示拟定用途。
- v3 在写法冲突时保留 `link_reason` 和被排除的 `rejected_choices`。同名候选中已有明确定义且其余均为空白导入项时沿用原消歧规则。仅一个有明确分类、其余均为仅含名称的通用占位项时，可优先链接该分类项并保留其他候选。两个具体义项冲突时继续待核，不会合并词库概念。
- `mention.node` 是本次图谱中的实体，`mention.concept` 是原文写法对应的词库概念。文档产品或观察对象可另有 `class_concept`、`class_name` 和 `class_binding`。查看 `reference` 的 `text`、`start`、`end`、`evidence` 和 `reason` 可定位共指依据。跨段时原段落与名称声明都可回查。按概念筛选也会返回关联到该概念的文档实体关系。
- 启用“表格属性”后，抽取器读取原版 DOCX 中的合并单元格和表头，区分按行列出的实体、转置属性表和勾选对比表。有明确主体和属性时，表头中的单位可用于解释数值。可解释的勾叉用极性表示。
- 在 `GET /api/tasks/{task}/graph` 或导出的 JSON 中，`relations` 存放关系断言。缺少明确主体、表头或取值依据的表格记录单列在可选的 `table_observations` 中。用每条记录的 `evidence`、`row_headers`、`column_headers` 引用查询顶层 `evidence`，用 `reason` 查看未生成关系的原因。按概念、谓词或实体类型筛选时省略这些记录。
- 新任务的 `predicate_source` 区分正文原词 `text`、表头 `header` 和表格结构归纳 `structure`。结构归纳的 `raw_predicate` 为 `null`，可通过 `context` 回查表头。单字母代号提及带有 `local_code`、原始单元格 `original` 和上下文，节点 ID 按语料版本、表号和代号隔离。图中以 `A · T5`、`A · T6` 区分同形代号。
- 新任务的完整导出中，`relation_candidates` 可含 `accepted`、`pending` 和 `excluded` 三种记录。`stage`、`reason`、`sources` 分别表示处理环节、原因和来源。`relation` 指向已入图关系，`also_accepted` 表示同一谓词起点另有关系入图。同一段落可能同时存在失败尝试和入图断言。按文档筛选时保留诊断，按图谱关系或实体类型筛选时省略诊断。
- `qualifiers`、`condition`、`measurements` 和 `inherited` 分别保存限定语、条件、测量值及主语继承标记。所有字符区间使用原文 Unicode 码点的左闭右开区间。缺少原文论元的候选会在 `missing` 中列出缺失项。

在仓库根目录运行 `.venv\Scripts\python.exe -B evaluate_relations.py T-025.json T-026.json T-027.json --holdout`，可比较从工作台下载的三份完整样例图谱。只运行 `evaluate_relations.py --holdout` 可离线比较中英文示例。标注口径与本轮结果见[首轮实施与回归](docs/开放式关系抽取改进.md#8-首轮实施与回归)。

运行 `.venv\Scripts\python.exe -B evaluate_p0.py` 可只读复现兽药样例的四组实验。使用 `--graph` 评测单份同版本图谱导出，使用 `--independent` 可脱离工作台运行独立英文片段。详见 [P0 质量验证](docs/P0-抽取质量验证.md) 和 [T-027 逐条审计](docs/T-027-关系质量审计.md)。

[P1 大模型辅助关系抽取实验](docs/P1-大模型辅助关系抽取实验.md)对照 Qwen4 批量与逐句提议、Decider 单问与四问核对，附逐请求耗时、token、显存、功耗及候选复核结果。运行 `.venv\Scripts\python.exe -B -m experiments.p1.verify` 可离线核对归档。实验不改变工作台任务或默认抽取流程。

[P1.1 至 P1.3 结构化关系抽取与按需复核](docs/P1.1-P1.3-结构化关系抽取与按需复核.md)支持只读加载完成任务、按句编号、开放引用、候选去重、预算限制和局部复跑。可先运行 `.venv\Scripts\python.exe -B -m experiments.p1.assist .workbench/preview --task T-028 --plan-only` 预览选句。参见[本轮优先复核清单](outputs/p1.1-1.3/优先复核.csv)。

[Thinking 开关对照实验](docs/P1-Thinking开关对照实验.md)在 T-028 的 59 个相同片段上逐句交替运行两组。[逐句报告](outputs/p1-thinking/index.html)可展开核对原文、提议、结构错误、推理用量和调用耗时。运行 `.venv\Scripts\python.exe -B -m experiments.p1.thinking_report outputs/p1-thinking --verify` 可离线核验。

[P1.3.1 按需开启 Thinking 重试](docs/P1.3.1-按需开启Thinking重试.md)已成为 P1 只读关系补充的默认策略。首请求关闭 Thinking，仅在模型输出结构校验失败时开启并纠错一次。合法空数组和原文定位失败不触发。运行 `.venv\Scripts\python.exe -B -m experiments.p1.assist_report outputs/p1.3.1 --verify` 可核对每次重试的原因、开关、计时及复核记录。

### 文档事实审核与关系聚合

在“图谱抽取”中进入[事实审核](http://127.0.0.1:3010/#graph-review/vet)或[关系聚合](http://127.0.0.1:3010/#graph-groups/vet)。也可在任务中点击“事实审核”，或在原文证据旁点击“审核此条”。支持按领域、词库、任务、语料版本、来源、抽取方式、审核状态、映射状态和证据结论筛选，当前范围可以导出 JSON。

专家可确认、修订、驳回及重新打开文档事实。聚合页区分关系行、去重证据、原文谓词位置、文档和来源家族，可选中证据建立义项、拆分或合并，注明反例和分歧。所有操作独立于本体反馈、发布和原始图谱。重启后端自动建表，无需重跑图谱任务。

P1 实验提议需要在“导入 P1”中预览并明确确认。现有 `outputs/p1.3.1/p1-review.json` 只适用于指纹匹配的 T-028。其他运行的打包命令、接口和统计口径见 [P2.0 与 P2.1 实施说明](docs/P2.0-P2.1-文档事实审核与关系聚合.md)。

### 建模建议与发布前预览

第一次使用可从“领域本体 → 建设向导 → 先做一次预览”开始。选择参考任务，点“带入预览 → 检查并预览 → 图上对照”。详见[从文档证据到领域本体](docs/从文档证据到领域本体-用户入门.md)中的 T-028 示例和建立 TBox 类层级的操作路径。

1. 打开 `#graph-groups/vet/T-028`，选择原文证据并点击“发起建模建议”。可以选择仅保留事实、关联待审项、转入词库、概念映射、类或谓词建模，也可以继续向已有草稿追加证据。
2. 在“领域本体 → 建模建议”核对来源、语境和版本，分别执行提交和转交。通过单条原文反馈新增谓词也需提供 `definition`。已发布谓词补表达可沿用定义。
3. 已转交的建模建议、审核项和图谱详情可带入相关待审变更，也可打开已关联的未归档方案。核对任务、范围和勾选项后点击“检查并预览”。可导出 JSON，或由专家保存为可查历史的方案。预览不发布、不改历史图谱，不启动新任务。

详见 [P2.2 至 P2.3.2 操作与接口](docs/P2.2-P2.3.2-建模建议与发布前预览.md) 和 [T-028 实测数据](outputs/p2.3.2/summary.json)。运行 `.venv\Scripts\python.exe -B -m unittest test_modeling -v` 可在临时数据库验证建议、转交、依赖和回放。

### 领域本体

打开工作台的“领域本体”（`#ontology/{domain}`）。默认显示生效本体图谱，支持搜索、聚焦邻接、查看原文依据和叠加拟议结构。“变更对照”可直达审核项，“建设进度”可查看缺口和处理入口。类修订与属性、映射发布版本分别显示。

在“本体类”中查看已生效的语义类型、上下位关系与定义，点击“查看类型与证据”进入原有类型审核流程。“对象属性”沿用关系谓词的编号、方向、主宾语类型和中英文表达，每行填写一条同方向表达，规范名也参与匹配。可指定一个主宾类型相反的已发布谓词作为逆属性。该关联支持双向查阅，不自动生成反向断言。

在图谱中选中生效类，可在“详情与证据”查看数据属性、出向与入向对象属性、类层级和概念映射。点击对象属性会选中对应的连线。“数据属性 → 新增”自动带入所属类。可在“审核与发布”中核对并发布，发布前可在“叠加拟议”中预览。下位类显示继承来源。修订时可以停用或恢复属性，原发布记录可回查。

也可以从“关系聚合”勾选正文或表格证据，发起“新增数据属性”建议。核对所属类、数据类型和单位后转交审核。选中记录含有一致的数值单位时可使用界面提示。属性定义与文档具体取值分开保存，数据属性不参与谓词匹配和映射试算。

在“概念映射”选择词库并搜索已发布概念，或从“概念索引”中的概念详情进入。可选择仅用于抽取时的类型核验、对应同一本体类、目标类的下位类、实例所属类或资源标识。新建默认仅核验类型，保留已有映射的语义。写法经消歧后共享概念的映射。显式指定的类优先用于关系校验。类型范围包括下位类。资源标识按文本保存，系统不请求外部地址。

| 入口 | 用途 |
|---|---|
| `GET /api/domains/{domain}/ontology?library={lib}` | 返回类、对象属性 `predicates`、数据属性 `data_properties`、指定词库的映射及本领域建模变更。已解除映射以 `link=none` 保留修订号。 |
| `POST /api/domains/{domain}/ontology/predicates` | 提交 `name`、`definition`、`subject_type`、`object_type`、`zh`、`en`、可选逆属性 `inverse_id` 和说明 `note`。表达为字符串数组。修订时传 `id` 和当前 `revision` 作为 `base`。以 `enabled=false` 申请停用。 |
| `POST /api/domains/{domain}/ontology/data-properties` | 必填 `name`、`class_id`、`definition`、`datatype`（`string`、`integer`、`decimal`、`boolean`、`date`）。数值可选 `unit`、`minimum`、`maximum`，字符串可选枚举数组 `allowed_values`。基数默认为 `min_count=0` 和 `max_count=null`。修订、停用及审核方式同对象属性。 |
| `POST /api/domains/{domain}/ontology/bindings` | 传 `library`、`library_version`、`concept`、`link`、匹配的 `class_id` 或 `resource_id`。关联方式为 `type_only`、`class`、`subclass`、`instance`、`resource` 或解除映射 `none`。初次 `base=0`，后续传该概念映射修订号。 |
| `POST /api/domains/{domain}/ontology/changes/{key}` | 指定成员 `expert`，分别用 `action=approve`、`reject`、`publish` 审核、驳回或发布。已通过的申请仍可退回。若被其他变更抢先发布，退回后按最新版本重新提交。 |

模型配置和原文反馈共用领域版本序列。每次明确发布才增加版本。新任务固定 `class_revision`、`ontology_version`、`binding_version` 和所用快照。已完成的历史任务保持原始结果。可用相同原件和词库分别开启、关闭概念映射，检查是否仅改变了具备类型依据的映射。

#### 对照验证示例

在隔离库使用《3.0-立题目的与依据-20250925.docx》和研发术语库 v1.2.2。以 T-026 为基线，将“寄生在、寄生于”作为规范谓词“寄生部位”的中文表达，主语类型限定为“病原/感染对象”。再为“心丝虫”关联测试资源并指定该类。原文 P35 有“心丝虫主要寄生在心脏和肺动脉”。以下为各次混合抽取的实测结果。

| 配置 | 关系总数 | 已映射 | 映射待核 | 未映射 |
|---|---:|---:|---:|---:|
| 未发布谓词的基线 | 27 | 0 | 0 | 27 |
| 仅发布谓词 | 27 | 0 | 2 | 25 |
| 同时启用已发布的概念映射 | 27 | 2 | 0 | 25 |
| 保留谓词，关闭概念映射 | 27 | 0 | 2 | 25 |

四组的主宾语及其提及、原文谓词区间、极性、语气、证据和 142 条表格记录均一致。单独使用本体引导模式时，测试中唯一的已发布谓词命中两条断言。此对照验证映射行为，关系准确率和召回率仍需独立标注评估。示例配置只在隔离库发布。

#### 本体反馈

在新任务的“原文证据”旁点击“本体反馈”，可以建议新增谓词或为已有谓词补充表达。提交后可在“审核与发布”中核对原文，由领域专家审核或驳回。通过后仍需单独发布。发布只影响之后启用本体谓词的本领域新任务。抽取本身不提交建议，也不修改词库、本体或历史断言。

- `GET /api/domains/{domain}/predicates` 获取已发布的谓词、版本、可选类型和本领域反馈。
- `POST /api/tasks/{task}/predicate-feedback` 以 `relation` 指定原断言，填写新谓词 `name`、`definition` 和可选 `subject_type`、`object_type`，或以 `target` 指定已有谓词。原始表达和证据由服务端读取。
- `POST /api/domains/{domain}/predicate-feedback/{key}` 提交 `expert`、`action` 与可选 `note`。动作分别为 `approve`、`reject`、`publish`。专家校验沿用本地工作台成员角色选择，共享部署时仍需接入可信的登录身份。

### 领域语义类型

打开 [语义类型](http://127.0.0.1:3010/#types)，选择领域。首次启动自动为已有概念和发现任务中的具体分类建立待审核建议，保持原有草稿、快照和历史审校记录。可直接提出类型，也可在“AI 生成”选择最多 20 份已解析文档，均匀抽样合计最多 8,000 字，并可附加最多 6,000 字原文。Qwen4 返回的引句需通过原文校验。生成结果可在本批建议中核对。

在“待审核建议”中查看原文并选择团队专家，补充定义和正反例后审核。通过、驳回、合并、保留待核或重新提审后，页面会保留筛选条件和审核专家，自动选中下一条建议。只保存编辑时仍选中当前建议。核对 AI 生成的批次时，处理完最后一条后可点“查看全部建议”返回完整队列。

当前单机版按所选成员的专家角色校验并记录操作人，尚无登录身份认证。类型合并会保留旧 ID 的指向，旧版快照和历史记录不变。候选页的类型选择立即保存，可撤销。类型缺失不阻止候选审校。

在“待审核建议”中可按来源、状态和关键词筛选。表头复选框只选择本页，点击“选择全部”可选中所有匹配项。翻页保留勾选，修改筛选条件会清空选择。批量删除仅适用于待审核和保留待核建议。专家确认后建议退出队列与可选类型，原始分类和历史快照保留，可在“变更记录”核对删除详情。

勾选后点“批量审核”可逐条选择结论，也可点“批量通过”“批量待核”“批量驳回”“批量合并”或“批量重新提审”预填结论。点击建议名称展开正反例、原文和语义查重结果。选择通过后可直接补充定义，展开后可改名。点击“待完善”定位首条需处理的建议。保留待核的建议需重新提审后才能通过。本批选择合并的建议共用一个已生效目标。

核对各结论的数量、审核专家和共同说明，点“确认提交”。若任一建议已被修改，整批均不生效。刷新列表后请重新核对。成功后可在“变更记录”逐条回查，当前筛选和 AI 生成批次的范围保持不变。

“AI 生成”自动执行领域内和批内语义查重。规范化核对中英文名与别名后，需进一步判断的建议复用本地 BGE 向量模型和 BM25 检索。两路各取前 5 名，以 RRF 融合取前 5 名，并补入所有写法或定义相同的可用类型。Decider 按类型逐项判断。定义不同的唯一同义目标还须通过双向包含核对。单向包含仅提示层级，冲突和不确定结果保留待核。新建议需专家确认。历史类型不会被批量重判或合并。

结果页显示每条建议的去向。“核对本批建议”只列出去重后的待审核与保留待核类型。类型详情中的“语义查重”可展开原建议、对比时的定义和例证、检索分数与判断，回查语料版本。首次启动自动创建 `type_checks` 表，已生效类型的新增证据保存在该表中，原修订不变。模型调用期间不占用数据库写锁，提交前若类型目录变化会返回 409，模型或检索失败会返回 502 或 503，本批均不写入。

| 接口 | 用途 |
|---|---|
| `GET /api/domains/{domain}/types` | 领域类型、引用统计、可用语料，可通过 `origin` 精确筛选来源 |
| `GET /api/domains/{domain}/types/{id}` | 类型详情、候选出处、引用概念和查重记录 `checks` |
| `POST /api/domains/{domain}/types` | 提交人工建议 |
| `POST /api/domains/{domain}/types/generate` | 按语料版本 ID 列表 `documents` 和粘贴原文 `text` 生成并查重。`decisions` 为逐项结论，`outcome` 取 `reuse`、`hierarchy`、`new` 或 `review`。兼容原有 `ids`（待审与待核 ID）、`reused`（复用的已生效类型数）、`skipped`、`segments` |
| `POST /api/domains/{domain}/types/batch-delete` | 提交 `expert`、可选的 `note` 和非空 `items` 数组，每项包含 `id` 和 `revision`。整批校验通过后返回已删除 ID 列表 `deleted` |
| `POST /api/domains/{domain}/types/batch-review` | 提交 `expert`、可选的 `note` 和非空 `items` 数组。每项含 `id`、`revision`、`action`（`approve`、`hold`、`reject`、`merge` 或 `resume`）。通过时可传与单条审核相同的完整 `fields`，合并时每项传相同的 `target`。返回按提交顺序更新的 `items`，修订冲突返回 409 |
| `POST /api/domains/{domain}/types/{id}/review` | 携带当前修订号、专家 ID、动作和可选字段审核，过期修订返回 409 |
| `GET /api/domains/{domain}/types/history` | 分页查看变更快照 |
| `GET /api/libraries/{lib}/types` | 当前词库所在领域可选的类型 |
| `POST /api/libraries/{lib}/candidates/{candidate}/type` | 传 `type_id` 选用、传 `name` 提议、传空对象取消指定 |

### Qwen4 补录与 Decider 裁决

从发现任务调用 AI 审校时附带查询参数 `task`。候选和逐概念报告中的 `type_context` 包含任务来源、类型建议和实际选择。若生效类型存在冲突或命中目标类型反例，`type_conflict` 说明转待核原因。

在“候选审校”中可对一条待审候选或当前页运行 **AI 审校**。从发现任务进入时，本页只包含该任务的候选。系统先用 BM25 和 BGE 召回当前词库已发布概念及草稿，补入规范名、英文名和其他写法精确命中的所有义项，再把候选原文、概念定义、证据原文和原图交给 Decider。每条候选独立提交，本页按顺序处理，后续候选可复用刚生成的草稿。

原文指称清楚且只有一个概念判为同义、其余均判为不同义时，写法和证据归入该概念的草稿。候选清楚且全部判为不同义时新建草稿，定义默认为原文写法。原文指称不清、任一判断不确定或多个概念判为同义时保留待核。检索失败、非空词库零召回或模型响应无效时保留待审校，页面显示可重试的错误。可在候选详情查看逐概念判断并按原有流程发布草稿。

接口为 `POST /api/libraries/{lib}/candidates/{candidate}/ai-review`。响应含候选状态、目标概念及逐概念审校记录，重复提交已完成的同次 AI 审校可取回结果。候选列表的 `ai_review` 字段也返回该记录。BGE 首次使用时下载固定版本并校验文件，默认缓存在 `.workbench/models/bge-small-zh-v1.5`。可用 `WORKBENCH_EMBEDDING_DIR` 指定包含 `model_quantized.onnx` 和 `tokenizer.json` 的离线目录。

在“候选审校 → 新增概念”中，定义默认填入当前候选的原文写法，可直接保存或编辑。点击“根据上下文生成”可让 Qwen4 依据候选的段落或表格上下文草拟定义。生成结果直接替换初始值，已有手工内容时点击“采用此定义”即可替换。在“概念索引 → 新增概念”中，可粘贴参考段落，留空时自动检索本领域使用中语料的最新版本。界面显示已逐字校验的引用及位置，采用建议后保存的定义和出处随词库快照导出。

接口 `POST /api/libraries/{lib}/definition-suggestions` 接收 `name`、`semantic_type`，可选 `candidate` 和 `context`。保存草稿或审校结果时，通过 `definition_suggestion` 提交已采用的建议 ID。

在“提交发现任务”中选择“本地管道 + Qwen4 补录 + Decider 裁决”。工作台先运行已有术语管道，再让 Qwen4 提议原文写法，用字符区间校验其出处后交给 Decider。审校记录保留提出依据、裁决及端点返回的概率。连接失败会在任务详情中列出对应文档和错误。

| 后端环境变量 | 默认值或用途 |
|---|---|
| `QWEN4_BASE_URL` | `http://127.0.0.1:8082/v1`，使用 OpenAI 兼容的 `/chat/completions` |
| `QWEN4_MODEL` | `qwen4-35b-a3b-ud-q4_k_xl`，可改为部署端注册的模型 ID |
| `DECIDER_URL` | `http://127.0.0.1:8084/v1/decisions` |
| `DECIDER_MODEL` | `perplexity-ai/pplx-decider-flash-v1.3`。原生服务须预先加载该模型 |
| `DECIDER_PROTOCOL` | `native` 发送 `state` 和具名 `questions/criteria`。兼容 Decisions 网关可设为 `openai`，发送 `model/input/questions/choices` |
| `QWEN4_API_KEY`、`DECIDER_API_KEY` | 对应服务要求 Bearer 鉴权时设置，密钥仅由后端读取 |
| `MODEL_TIMEOUT` | 模型请求读取超时，默认 180 秒 |

模型推理端点独立部署。默认的“spaCy · textacy · PyATE”任务在本机即可处理上传内容。后端测试使用临时数据库和 HTTP 契约测试端点，运行命令为 `.\.venv\Scripts\python.exe -m unittest discover`。

## 命令行术语管道

`domain_terms` 是一个 spaCy 管道组件。textacy 逐句生成候选并用 SGRank 给出篇内名次。PyATE 根据整批文档的候选频次和短语嵌套关系计算术语分数。默认使用 `cvalues`，也支持 `combo_basic`。提供已有术语表时，输出只保留尚未收录的候选。

## 批量运行

工作区已配置 Python 3.10 的虚拟环境和中英文模型。下面的命令分别处理两个语种，每个 UTF-8 文本文件视为一篇文档。目录会递归读取其中的 `.txt` 文件。`--known` 可省略，词表每行写一个术语。

```powershell
.\.venv\Scripts\python.exe term_pipeline.py --lang zh --algorithm cvalues --known known-zh.txt -o new-zh.jsonl corpus/zh
.\.venv\Scripts\python.exe term_pipeline.py --lang en --algorithm combo_basic -o new-en.jsonl corpus/en
```

在新环境中安装依赖和模型可使用以下命令。

```shell
python -m pip install -r requirements.txt
python -m spacy download zh_core_web_sm
python -m spacy download en_core_web_sm
```

在现有 Python 程序中，导入组件后即可添加到已经完成分句和词性标注的管道。

```python
import spacy
import term_pipeline

nlp = spacy.load("zh_core_web_sm")
nlp.add_pipe("domain_terms", config={"algorithm": "cvalues"})
doc = nlp("储能变流器根据荷电状态（SOC）调整输出功率。")
print(doc._.domain_terms[:5])
```

对一批文档使用 `score_document=False`，将 `nlp.pipe(records, as_tuples=True)` 的结果交给 `term_pipeline.rank_corpus()`。每条输入为 `(原文, 文档标识)`。此时 PyATE 在整批候选上计分，命令行采用这一方式。

## 用领域词库召回中英文新术语

中文可以加载清华 THUOCL 医学词库，再叠加本项目的药学词表。英文可以直接加载美国国家医学图书馆（NLM）的 **2026 MeSH Descriptor XML**。两份完整资源均已随项目提供，推理时从本地读取。

```powershell
.\.venv\Scripts\python.exe term_pipeline.py --lang zh --lexicon lexicons/THUOCL_medical.txt --lexicon lexicons/pk-aliases-zh.txt --assay-roles -o new-zh.jsonl corpus/zh
.\.venv\Scripts\python.exe term_pipeline.py --lang en --lexicon lexicons/desc2026.gz -o new-en.jsonl corpus/en
```

| 资源 | 内容与用途 |
|---|---|
| `lexicons/THUOCL_medical.txt` | 使用了清华大学开放中文词库。医学词表共 18,749 行，收录“药物代谢动力学”“药物动力学”和“药动学”。Han 等，THUOCL，2016。[原始发布与引用说明](https://github.com/thunlp/THUOCL/tree/f694ce779b2a066bfdff2c71a0bd7cfff81fe1ef) |
| `lexicons/pk-aliases-zh.txt` | 项目维护的简称和领域词性，包括原文写法“药代动力学”。每行一个词，可用制表符添加 `NOUN`。普通词表和 THUOCL 的“词＋DF”两列格式也可直接加载。 |
| `lexicons/desc2026.gz` | NLM 的 2026 英文 MeSH 描述词与入口词。支持直接读取官方 `.xml` 或 `.gz`。随附的 `lexicons/mesh-pk-en.txt` 从同一版本提取 7 个药代相关概念的 58 种写法，适合小范围试验。[NLM 数据下载](https://www.nlm.nih.gov/databases/download/mesh.html) · [Pharmacokinetics，D010599](https://id.nlm.nih.gov/mesh/D010599) · [NLM 使用条款](https://www.nlm.nih.gov/databases/download/terms_and_conditions_mesh.html) |

中文词库在标注前按原文位置从左到右匹配，同一起点优先取最长词。分词边界落在词条内部时会重新切分。带 `NOUN` 的中文词条在通用模型标注后校正完整词的词性。例如原文中的“药代动力学”成为一个名词 token，“药代动力学试验”仍可作为新组合输出。“药代”单独出现时按实际上下文标注。英文按完整单词匹配，保留原始分词，对普通词忽略大小写，对词表里的 `AUC` 这类单个缩写区分大小写。

方向规则逐句运行，`example.structure` 给出中心词的原文字符区间和修饰方向。前置规则从名词中心向左扩展，可保留中文“的”和术语内部连字符。后置规则支持两种语言的括号限定，以及英语依存句法中由中心词支配的介词短语。

| 方向 | 示例 |
|---|---|
| `pre` 前置 | 药代动力学试验、systemic bioavailability |
| `post` 后置 | 清除率（游离药物）、volume of distribution |
| `both` 两侧 | apparent volume of distribution |

`--lexicon` 可重复传入，自动启用方向规则。词典完整命中参与计数，最终输出排除已知词和切进已知词内部的截短片段。仅测试方向规则时使用 `--head-patterns`。原有 `--known` 只在输出时排除已有词。评估脚本也接受 `--lexicon` 和 `--head-patterns`，会从金标中排除词典已有的完整术语。

```python
import spacy
from term_pipeline import add_term_pipeline

nlp = spacy.load("zh_core_web_sm")
add_term_pipeline(nlp, lexicons=["lexicons/THUOCL_medical.txt", "lexicons/pk-aliases-zh.txt"])
doc = nlp("后续开展药代动力学试验。")
print([(t.text, t.pos_) for t in doc])
print([r for r in doc._.domain_terms if r["term"] == "药代动力学试验"])
```

## 按角色组合中文试验名称

处理药学文本时可以启用 `--assay-roles`。在 Python 中，在 `domain_terms` 前加入 `nlp.add_pipe("zh_assay_roles")` 即可。输出中 `example.roles` 保存各角色的原文、标签和字符区间，`doc._.assay_mentions` 保存当前文段内每一次结构命中。

```powershell
.\.venv\Scripts\python.exe term_pipeline.py --lang zh --assay-roles --algorithm cvalues -o assay-terms.jsonl corpus/zh
```

这条规则从对象（小鼠、大鼠、豚鼠、仓鼠）或条件（体内、体外）开始，两种成分也可相邻。中间是以“位点、微核、畸变、突变”之一收尾的目标片段，结尾为“试验”。目标片段可包含名词性修饰成分。例如“体内微核试验”输出 `体内[条件] 微核[目标] 试验[项目]`。这里的“目标”是用于拼接名称的文本角色。完整名称按原文位置进入候选池，同一处命中只计一次。PyATE 仍按分词和语料频次计分。

## 候选和排序

- 候选取并集。逐句检查 1 至 6 个 token 的组合，涵盖名词短语、技术标识符及部分中文动词结尾的复合词。英文同时使用 PyATE 的词性模式，可找回 `state of charge` 一类含介词的术语。边界处理可将 `DC converter` 在 `DC-DC converter` 中的命中扩回完整拼写。
- 中文还用 jieba 的通用词典和词性标注提取连续名词短语。比如在“使用板式换热器”中，jieba 切出“板式 / 换热器”，支持恢复完整边界。两套分词按原文字符区间合并，同一次出现只计一次。起止落在 spaCy token 内的候选也保留在排名和字符位置记录里。[jieba 词性标注](https://github.com/fxsjy/jieba#5-词性标注)
- PyATE 0.5.5 用空格计算词数。组件向 `technical_counts` 传入带分词边界的计数键。同一次命中有两套切分时采用 jieba 短语的切分，同一原文在多处出现时使用最常见的切分。`have_single_word=True` 保留单词术语和缩写。[PyATE 0.5.5](https://pypi.org/project/pyate/0.5.5/) · [textacy SGRank](https://textacy.readthedocs.io/en/latest/_modules/textacy/extract/keyterms/sgrank.html)
- 排序使用倒数排名融合，常数为 60。依据包括语料级 PyATE 名次、逐篇累积的 SGRank 排名票数、形如“全称（缩写）”的括号线索。中文额外按 jieba 完整短语的命中文档数排序，输出字段为 `jieba_docs`。每项有正分才贡献一票，只有一路支持或得零分的候选仍保留。括号线索用于排序，别名关系需要结合原句确认。
- 每条输出包含原文写法、融合分、PyATE 原分、候选命中次数 `matches`、命中文档数 `matched_docs` 和一个实例。实例的 `start`、`end` 为相对于解码后原文的 Python 字符偏移，支持 `text[start:end]` 回查。合并时折叠空白，并将三个及以上字母的普通英文首字母大写词统一为小写，保留 `SOC`、`SiC` 等写法的大小写。

## 验证新词发现效果

评估文件为 UTF-8 JSONL，每行包含一篇文档的 `text` 和人工标注的完整术语列表 `terms`。脚本按语种对规范化后的术语类型去重，输出单用 SGRank 和两种融合配置的候选召回率、Precision@K、Recall@K。传入 `--known` 会从预测和金标中同时排除已知术语。

```powershell
.\.venv\Scripts\python.exe evaluate_terms.py --lang zh --k 5 examples/hvac-zh.jsonl
.\.venv\Scripts\python.exe evaluate_terms.py --lang zh --k 5 --no-jieba examples/hvac-zh.jsonl
.\.venv\Scripts\python.exe evaluate_terms.py --lang zh --k 5 examples/water-zh.jsonl
.\.venv\Scripts\python.exe evaluate_terms.py --lang en --k 5 examples/hvac-en.jsonl
```

随附暖通样例每个语种各有 3 篇文档、9 个标注术语。候选召回率统计完整词表，Precision@5 统计排在最前的 5 条。实际使用时应在独立标注的目标领域文档上选择算法。

| 语种 | 方法 | 命中术语 / 金标 | 前五命中数 |
|---|---|---:|---:|
| 中文 | SGRank | 3/9 | 1/5 |
| 中文 | 融合 C-Value，关闭 jieba | 6/9 | 2/5 |
| 中文 | 融合 C-Value，开启 jieba | 9/9 | 3/5 |
| 中文 | 融合 ComboBasic，关闭 jieba | 6/9 | 1/5 |
| 中文 | 融合 ComboBasic，开启 jieba | 9/9 | 4/5 |
| 英文 | SGRank | 6/9 | 4/5 |
| 英文 | 融合 C-Value | 9/9 | 4/5 |
| 英文 | 融合 ComboBasic | 9/9 | 4/5 |

暖通样例中，3 个漏词都能对齐 spaCy 的原文跨度。旧管道把“热回 / 收通 / 风机”和“板式 / 换 / 热器”中的动词排除在名词修饰成分之外，又把标成形容词的“控制器”排除在单词候选之外。加入第二套分词后，候选数从 41 增至 44，多出的 3 项恰好是这 3 个标注术语。

另用 3 篇未参与规则调整的水处理样例验证。候选从 23 项增至 26 项，10 个标注术语中命中数从 4 增至 5。C-Value 的前五命中均为 2 个，ComboBasic 从 1 个增至 2 个。两个小样本用于定位错误和检查迁移效果，目标领域的召回率仍需单独验证。
