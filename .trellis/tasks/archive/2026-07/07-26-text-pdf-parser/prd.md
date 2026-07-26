# PDF 与 CSV 格式扩展

## Goal

在不复制文档详情、直接索引、图索引、节点写入、重建、删除或来源代际发布工作流的前提下，为统一解析框架同时增加本地文本型 PDF 与 CSV 支持。两种格式分别通过项目自有 Parser Protocol 输出统一的 `ParsedDocument` / `TextBlock`，并沿现有共享链路进入 `Chunk` 与 LlamaIndex `TextNode`。

## Background

- 本任务是父任务 `07-24-unified-document-parsing` 的第二个独立交付，位于“统一解析核心与 Markdown 兼容迁移”之后；用户已将原本相邻的 PDF、CSV 交付合并到本任务。
- 当前生产 Parser Registry 只注册 `MarkdownParser`，项目没有 PDF 解析依赖或生产 PDF 路径。
- 统一领域模型已经提供一页起算的 `SourceSpan.page_number`，并支持标题、来源定位和保守的表格结构。
- 父任务已确认文本型 PDF 使用本地解析器作为默认路径；LlamaParse/托管解析、扫描 PDF OCR、独立图片和多模态属于后续独立任务。
- 已选择 PyMuPDF 作为本地 PDF 引擎，以便后续复用页内图片、坐标块和阅读顺序能力。AnyRAG 是用于项目经历展示的个人开源项目，仓库采用 AGPL-3.0；未来闭源或商业部署需重新评估 PyMuPDF 商业授权。

## Requirements

### Unified Flow and Scope

- 实现一个遵循现有 Parser Protocol 的文本型 PDF Parser，并通过 `application/pdf` 与 `.pdf` 注册到 Parser Registry。
- 实现一个独立但遵循同一 Parser Protocol 的 CSV Parser，并通过 `text/csv` 与 `.csv` 注册到同一个 Parser Registry；CSV 不得拥有格式专用索引或发布流程。
- 所有输出必须是统一的、有序 `tuple[ParsedDocument, ...]`；PDF/CSV 必须复用现有来源加载、准备、切块、TextNode、直接/图索引、来源代际发布、重建和删除流程。
- 本任务依赖统一解析核心完成生产链路切换；若前置任务尚未满足共享 Publisher 与活动代际可见性要求，本任务不得复制旧 Markdown 路径来绕过依赖。

### CSV Contract

- 一个 CSV 来源固定映射为一个 `ParsedDocument`；首行为表头，每个后续数据行映射为一个有序 `TextBlock`，不按行创建独立逻辑文档。
- `SourceSpan` 增加一行起算的 `row_number`，CSV 数据行可追溯到原文件行号；不适用于 Markdown/PDF 时保持 `None`。
- 首版不要求用户配置主键、分组列或逐行业务身份；行级独立管理与业务分组留给后续可配置来源/数据库连接器。
- CSV 只接受 UTF-8 与 UTF-8 BOM；不启用 GBK 或其他编码猜测。
- CSV 分隔符只在逗号、分号、Tab 和竖线中确定性检测；检测不唯一或任一数据行列数与表头不一致时返回稳定错误，不静默修复。
- CSV 必须包含非空且不重复的表头；空单元格保留为空字符串，空行跳过但不得改变后续行的真实 `row_number`。
- CSV 解析使用 Python 标准库 `csv`，不为此引入 pandas。
- 每个 CSV 数据行映射为 `TextBlock(kind="table")`；其 `TableData.headers` 保留原始列顺序，`rows` 只包含当前一行，不额外生成重复整表 Block。
- CSV 行的 Embedding 文本按原始列顺序生成确定性的 `列名: 值` 行；空值仍保留列名，字段内换行确定性转义，确保单个 Block 独立检索时仍有列语义。

### PDF Contract

- PDF 标题优先取经过清洗的 `/Title` metadata；为空、含控制字符或超过 256 字符时回退到文件名去扩展名。CSV 标题固定为文件名去扩展名。
- 不使用字体大小或版面启发式猜测 PDF 标题；标题只用于展示和检索元数据，不参与来源、文档或版本身份计算。
- 默认本地解析引擎使用 PyMuPDF；业务领域模型和 Parser Protocol 不得依赖 PyMuPDF 类型，避免第三方对象穿透共享链路。
- 一个 PDF 来源固定映射为一个 `ParsedDocument`；各页产生零到多个带页码的有序 `TextBlock` 并保留在同一逻辑文档中，不按页创建独立逻辑文档。
- PDF 内容必须保留来源文件名、稳定来源身份、页码、文本顺序和可追溯来源区间；页码沿用一页起算语义。
- PDF 表格沿用统一 `TableData` 契约：PyMuPDF 能可靠识别表头、行列和单元格时输出结构化表格；缺失单元格、合并单元格、跨页或阅读顺序不可靠时显式降级为 `text_only`。
- 表格无论是否结构化都必须保留用于 Embedding 的忠实文本；表格区域不得同时作为普通正文重复进入索引。
- 本地解析必须离线工作，不要求 LlamaParse、OCR、云服务凭据或网络访问。
- 整份 PDF 无可提取文字且包含栅格内容时返回 `OCR_REQUIRED`；既无文字也无栅格内容的真正空白 PDF 返回 `EMPTY_DOCUMENT`。两者都不得生成或发布空 `ParsedDocument`。
- 混合 PDF 只要存在可提取文字即可生成文档；无文字或仅图片页面暂不进入索引，但必须记录结构化警告及一页起算的被跳过页码。
- 新增格式无关的 `ParseDiagnostic`，以稳定代码、严重级别和类型化来源定位表达解析诊断；禁止塞入任意 metadata 字典。
- 混合 PDF 为每个跳过页面记录 `OCR_SKIPPED_PAGE`。诊断随成功来源代际原子提交，失败代际不得覆盖旧活动诊断。
- API 文档详情返回完整解析警告，列表仅返回是否存在警告；前端列表显示警告状态，详情显示警告代码与页码。
- 损坏 PDF 与需要密码但未提供密码的 PDF 分别返回 `INVALID_PDF` 和 `PDF_PASSWORD_REQUIRED`，不得误报为 `OCR_REQUIRED`。
- 解析失败必须映射为安全、确定性的 Parser 错误，不泄漏绝对路径、原始内容或任意 PDF metadata。

### Product Workflow and Limits

- PDF 与 CSV 必须接入现有用户文档工作流：后端上传、列表、详情、删除、索引与重建，以及前端文件选择和状态展示；三种格式由同一个 Registry 路由。
- API 必须按经过验证的扩展名与实际媒体类型处理 Markdown、PDF 和 CSV，扩展名/媒体类型冲突时拒绝请求，不依赖客户端声明静默选择 Parser。
- PDF 上传最大 50 MiB、最多 500 页、提取后的 UTF-8 文本最大 20 MiB；CSV 上传最大 20 MiB、最多 100,000 个数据行、256 列、单元格最大 64 KiB。
- Markdown 保持现有 2 MiB 上限。本任务不得顺带放宽 Markdown 资源策略。
- 任一资源上限超出时必须在切块与发布前返回 `SOURCE_LIMIT_EXCEEDED`；禁止截断、抽样或部分发布后返回成功。
- 设计必须为 PDF 内嵌图片以及未来 Markdown 图片保留统一扩展边界；本任务只处理可提取文本，不提取或持久化图片二进制，也不做 OCR 或多模态描述。
- 原始 PDF 仍由来源层保留；含图片的文本型 PDF 必须能够正常提取文字，图片不得破坏页序与文字顺序。统一 `DocumentAsset` / `ImageAsset` 模型由后续独立任务定义，并供 PDF 与 Markdown 共用。
- 仓库必须增加 AGPL-3.0 许可证文件和 PyMuPDF 第三方声明；未来闭源或商业部署前必须重新评估并取得适用的商业授权。

## Acceptance Criteria

- [x] 文本型 PDF 能通过现有 Registry 确定性选择本地 Parser，并输出统一领域模型。
- [x] CSV 能通过同一 Registry 确定性选择 CSV Parser，并按确认的粒度输出稳定、有序的统一领域模型。
- [x] CSV 表头只保存一次，每个数据行产生一个带正确 `row_number` 的 TextBlock；文件内插入、删除或重排不会被误解释为可独立发布的行级文档。
- [x] UTF-8/BOM、四种允许的分隔符、重复/空表头、歧义方言、错列、空值和空行均有确定性离线测试。
- [x] CSV 行 Block 的列顺序、空值、内嵌换行、结构化 `TableData` 和 Embedding 文本逐字段可预测，且不会额外索引重复整表文本。
- [x] PDF metadata 标题的正常、空值、控制字符和长度边界，以及 PDF/CSV 文件名回退均有测试；标题变化不改变稳定身份。
- [x] 多页 PDF 的文本顺序和一页起算页码有固定离线夹具与逐字段断言。
- [x] 含页内图片的文本型 PDF 夹具能够稳定提取可用文字，图片不会被误写为文本或打乱页序。
- [x] 可靠 PDF 表格映射为结构化 `TableData`；不可靠或跨页表格降级为 `text_only`，文本不丢失且索引内容不重复。
- [x] PDF Parser 产出的内容能够经共享 Chunker、TextNode Adapter、直接索引和图索引路径处理，且没有格式专用 Publisher。
- [x] 用户可从现有前端上传 PDF/CSV，并完成列表、详情、索引、重建和删除；Markdown 工作流保持兼容。
- [x] PDF/CSV 字节、页数、提取文本、行数、列数和单元格边界均有上限前后值测试，任何超限都不会产生新活动代际。
- [x] 加密、损坏、空白、纯扫描及混合页面等边界均有明确的成功或失败语义和离线测试。
- [x] 纯扫描 PDF 不发布空内容；混合 PDF 可索引文本部分，并能从结构化诊断中得到全部被跳过页码。
- [x] 解析诊断与成功来源代际原子切换；失败/取消/租约丢失保留旧诊断，API 与前端能够显示活动代际的警告状态和跳过页码。
- [x] 不安装或配置 LlamaParse/OCR 服务时，文本型 PDF 路径仍能完整工作。
- [x] Markdown 既有解析、索引生命周期和 API 行为不回退。

## Out of Scope

- 扫描 PDF 的 OCR 降级。
- LlamaParse 或其他托管解析 Adapter。
- 独立图片 OCR、多模态描述和视觉问答。
- 数据库连接器及外部同步游标。
- 为 PDF 复制一套索引、发布、重建或删除流程。

## Notes

- 父任务：`../07-24-unified-document-parsing`。
- 前置任务：`../archive/2026-07/07-24-unified-parser-core`（已完成并归档）。
- 这是复杂任务；启动实现前必须补齐并审核 `design.md` 与 `implement.md`。
