# Harden Markdown chunking and cleaning

## Goal

把 Markdown 摄取从字符切片原型升级为可重复、可追溯、可安全重建索引的解析→清洗→切片流水线。清洗发生在解析与切片之间；切片仍保留 Markdown 结构和原文定位，不能把代码、表格或列表当作普通噪声清掉。

## Confirmed Repository Facts

- `src/backend/chunkers/markdown_chunker.py` 当前使用 `CharacterTokenizer`，按字符窗口切片，未跟踪 fenced code、标题层级或字符偏移。
- `MarkdownChunk` 是同步 LlamaIndex 与异步 graph indexing 的共同边界；`document_library.py` 的 detail/index/async index 都直接调用默认 chunker。
- `CollectionIdentity`、`DocumentState`、`DocumentGeneration` 已把 `chunking_policy_version` 纳入索引兼容性判断；graph 空文档路径仍硬编码旧 policy。
- `ChunkRecord` 与 Chroma graph `VectorRecord` 是 chunk 元数据的持久化边界；现有设计文档要求原文切片精确、不在 chunker 内清洗。
- `tiktoken` 已被 graph prompt budget 使用，`tokenizers` 已存在于当前锁文件；默认测试必须离线且不能访问付费 provider。

## Requirements

- 使用真实、确定性的 `BAAI/bge-m3` Hugging Face fast tokenizer 计算 chunk token 数，不再以 `CharacterTokenizer` 作为生产默认；生产只从本地缓存加载，缺失时显式报配置错误，不在启动时隐式下载。tokenizer 可注入离线测试替身；现有 `tiktoken` 继续只负责 LLM prompt budget。
- 清洗层位于 Markdown 解析与 chunker 之间：移除不可见控制字符、规范无意义空白与重复空行；仅将连续出现 3 次及以上、完全相同的普通 prose 段落折叠为 1 份。不得对非相邻内容去重，也不得去重或改写标题、列表、引用、表格、HTML、代码围栏和缩进代码。
- 解析标题时跟踪 ATX 标题层级，输出 `heading_path`；fenced backtick/tilde code block 内的伪标题不得成为边界。
- 优先按标题章节切片；完整保留表格、列表和 fenced code block。仅当单个章节超过上限时才使用滑动窗口；overlap 按 tokenizer token 边界计算。
- 清洗结果必须携带从清洗后字符边界到上传原文字符边界的确定性映射。每个 chunk 输出 tokenizer token 数、指向原始 Markdown 的 `start_offset`/`end_offset` 半开字符偏移，并满足 token 上限；chunk 文本是清洗后文本的精确连续子串，offset 能定位产生该 chunk 的原始跨度。
- 为切片规则、清洗规则和 tokenizer 选择定义 `chunking_policy_version`。规则或 tokenizer 变化必须使同步 SQLite/Chroma 与异步 graph generation 不再视为 unchanged，并触发重新索引。
- 相同原文、清洗配置、tokenizer、上限、overlap 和 policy version 必须产生相同 chunk 顺序、ID、元数据和偏移。
- 为新的字段和版本化行为增加离线单元/集成回归测试，覆盖空文档、fenced heading、标题层级、章节拼接、超长章节、token overlap、Unicode/不可见字符、表格/列表/代码保真、同步与 graph 重新索引。

## Acceptance Criteria

- [ ] 任一输出 chunk 的真实 tokenizer token 数不超过配置上限；overlap 只在超长章节中出现并落在 token 边界。
- [ ] 每个 chunk 的 `start_offset:end_offset` 在原始 Markdown 上定位产生该 chunk 的原文跨度；offset 单调、半开、不越界，清洗边界映射可证明其来源。
- [ ] fenced code 中的 `# heading` 不切章节；普通 ATX 标题生成正确的 `heading_path`。
- [ ] 表格、列表和代码围栏在 chunk 边界处尽量保持完整；未超长章节不会被窗口化拆开。
- [ ] 清洗移除目标空白/不可见字符和无意义重复内容，但代码、表格、列表与 Markdown 结构内容不被过度规范化。
- [ ] 同输入与规则得到字节级相同的 chunk 文本、ID、token 数、heading path 和 offsets。
- [ ] 修改 policy version、tokenizer、chunk 上限/overlap 或标题/清洗规则后，旧 indexed 状态不会返回 unchanged；同步和 graph 路径都要求重建。
- [ ] 现有索引、文档详情、graph generation、TextNode/VectorRecord 和 SQLite chunk 记录继续通过测试，且默认测试不访问网络。

## Out Of Scope

- 不引入语义切片、LLM 清洗、LangExtract、通用文件格式解析或新的队列/后台索引系统。
- 不改变 Chroma/SQLite 跨存储非原子写入的既有事务边界；本任务只扩展 chunk identity 与元数据。
