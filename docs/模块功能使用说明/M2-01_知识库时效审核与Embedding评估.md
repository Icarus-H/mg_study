# M2-01 知识库时效审核与 Embedding 评估

> 核对日期：2026-12-18。范围：客服默认导入的 6 份客户资料，以及 Python 客服 RAG 的向量检索。
> 结论：官方政策资料发现数项错误或过期说法，不能直接作为确定政策回答；公司项目资料须由业务负责人确认合同、合作院校和当前招生批次。

## 1. 文档日期和审核结论

| 资料 | 文件日期/来源记录 | 核对结果 | 后续处理 |
| --- | --- | --- | --- |
| docs/公司信息/企业信息.docx | Word 元数据最后修改：2025-08-13 | 公司简称、1981 年创办、2024 年 3 月划转、地址和邮箱与公司官网相符。官网也刊载“98%以上签证通过率”；客服电话未在官网页面查到。 | 业务负责人确认电话和所有服务范围；“98%”补充统计周期、样本和口径，不作为签证结果保证。 |
| docs/公司信息/问答对文本版.txt | 无版本号、无生效日期 | 含项目收费、人民币换算、薪酬、0 学费、100% 推荐就业等承诺型信息；没有合同或招生批次作为依据。 | 暂不确认这些数字仍适用于当前批次。由项目负责人逐项核对收费表、合作方书面条款和就业口径。 |
| docs/公司业务/新加坡国际本硕升学计划.docx | Word 元数据最后修改：2025-08-12 | 学费、学制和实习薪酬是项目层面的信息，不等于新加坡通用政策。 | 项目负责人按当前招生批次确认院校、专业、收费、实习条件、学历颁发方及就业条款。 |
| docs/公司业务/中德精英人才共建计划.docx | Word 元数据最后修改：2025-10-27 | 880/950/1030 欧元/月及总补贴是具体项目方案，可能随雇主、职业、年份改变。 | 以当前企业培训合同和税前/税后口径复核；未经确认，不向客户承诺固定津贴。 |
| docs/留学政策/新加坡留学政策指南.docx | Word 元数据最后修改：2026-05-09 | 包含与 ICA/MOM 页面不符的学生准证费用、普遍资金冻结、工作许可、EP/STEM 和 PR 承诺；部分 2026 数字、奖学金和薪资数据未附官方出处。 | 先从客户知识库撤下或将错误段落隔离；按本报告第 2 节用官方页面改写，再由政策负责人复核。 |
| docs/留学政策/德国留学政策指南.docx | Word 元数据最后修改：2026-05-10 | 部分 2026 年数据正确，但有蓝卡永居语言期限颠倒、过期 2025 奖学金截止日、未经证实的“4 年入籍”等内容。 | 按本报告第 2 节修正，并移除过期申请日期和无官方依据的就业/入籍保证。 |

上述 DOCX 日期来自文件内部属性；它与 Git 文件时间、系统导入时间及政策生效日期不是同一概念。公司网站目前公开了“98%以上签证通过率”，但对客使用前仍应留存内部统计口径和证据。[公司介绍](https://www.gdjyfw.cn/About.html)、[国际留学项目介绍](https://www.gdjyfw.cn/Internationalstudyabroadprogram)

## 2. 官方政策抽查发现

### 新加坡

- 学生准证只适用于获批学校的全日制课程；官方 ICA 页面按学校类型说明申请条件和费用。高等院校新申请处理费为 S$45；签发费为 S$60，适用时另收 S$30 多次入境签证费。知识指南把申请费写成 S$30，并把学生准证申请描述成普遍要求“冻结存款”，应删除或逐个学校核实。[ICA 学生准证总览](https://www.ica.gov.sg/information-and-e-services/long-term-visit-and-study/student-s-pass)、[ICA 高等院校申请条件与费用](https://www.ica.gov.sg/information-and-e-services/long-term-visit-and-study/student-s-pass/student%27s-pass-application-renewal/institutes-of-higher-learning)
- 学期中免工作准证每周最多 16 小时，只适用于 MOM 列明的学校、持有效学生准证的全日制学生；符合课程要求的实习另按规定处理。不能写成所有学生都可自由兼职或假期工作不受限制。[MOM 外国学生工作豁免条件](https://www.mom.gov.sg/passes-and-permits/work-pass-exemption-for-foreign-students)
- 当前 EP 起薪门槛为非金融业 S$5,600、金融业 S$6,200，并需满足 COMPASS 等条件；官方已公布自 2027-01-01 起新申请门槛分别提高至 S$6,000 和 S$6,600。不是“STEM 自动获批”，也不能把毕业等同于拿到 EP。[MOM EP 资格与门槛](https://www.mom.gov.sg/passes-and-permits/employment-pass/eligibility)
- ICA 对 PR 申请列明资格类别并说明一般处理时间为 6 个月；没有官方依据支持“EP 满 1 年即可获批”或固定 PR 年度名额增长的承诺。[ICA PR 申请](https://www.ica.gov.sg/information-and-e-services/citizenship-and-permanent-residence/permanent-residence)
- 学校学费、学费津贴、奖学金金额和就业薪资应按学校、专业、年份分别注明来源。比如 NUS 与 NTU 公布的 2025 届毕业生薪资来自各自毕业生调查，不能推成所有学校/所有专业的起薪。[NUS 2025 届调查](https://news.nus.edu.sg/nus-graduates-demonstrate-resilience-in-a-cautious-job-market)、[NTU 2025 届调查](https://www.ntu.edu.sg/research/research-at-ntu/detail/steady-employment-outcomes-for-ntu-class-of-2025)

### 德国

- 992 欧元/月、11,904 欧元/年与 DAAD 当前说明一致（自 2025-01-01 起）；但德国外交部说明所需金额依停留目的而异，申请人应以负责的使领馆或领事服务门户为准。不要把这一数额表述成唯一的资金证明方式。[DAAD 申请要求](https://www.daad.de/en/studying-in-germany/requirements/overview/)、[德国外交部资金证明说明](https://www.auswaertiges-amt.de/en/visa-service/buergerservice/faq/08-finanzierung)
- 学生工作规则为每年 140 个整天或 280 个半天；官方也提供学期内每周 20 小时的替代规则。指南应写清楚适用范围和替代关系，避免让人理解为两项限制需要同时满足。[德国官方学习与工作说明](https://www.make-it-in-germany.com/en/study-vocational-training/studying-in-germany/work)
- 2026 年欧盟蓝卡门槛为一般职业 50,700 欧元、短缺职业及符合条件的新入职者 45,934.20 欧元；指南中的“STEM 只需 43,800 欧元”已不适用，并遗漏部分申请所需的联邦就业局批准条件。[德国官方蓝卡要求](https://www.make-it-in-germany.com/en/visa-recognition/visa-types/eu-blue-card)
- 蓝卡永居期限在指南中把语言等级写反了：通常 27 个月并达到 A1；达到 B1 可缩短到 21 个月。[德国官方永居说明](https://www.make-it-in-germany.com/en/arriving-living/long-term/settlement-permit)
- 德国官方入籍说明要求通常已合法居住超过 5 年；指南的“技术人才 4 年”“2026 入籍新政”等说法没有找到当前官方依据，应移除。[德国官方入籍要求](https://www.make-it-in-germany.com/en/arriving-living/long-term/naturalisation)
- TUM 学费取决于具体项目；当前页面列出本科通常 2,000/3,000 欧元、硕士 4,000/6,000 欧元每学期，并已公布 2027/28 学年调整。应链接具体专业页面，不用“全校统一价”。[TUM 国际学生学费](https://www.tum.de/en/studies/fees/tuition)
- 指南中仍有 2025 年奖学金截止日期。逐项过期的日期应删除，改为链接项目官方页面和“以当年开放时间为准”。

## 3. 生效日期处理

原配置把所有未显式填写日期的文档都标为 2026-12-15。这会把导入日期误当成资料生效日期，掩盖 2025 年公司项目文件和 2026 年 5 月政策文件的实际来源时间。

已将默认值改为“未核验”。导入人只有在核实来源后才填写实际生效日期；DOCX 创建/修改日期只能帮助追溯文件版本，不能自动当作政策生效日。已存在的数据库记录不会被这次配置修改自动回填，完成业务复核后需重新导入对应资料，并检查 /api/lvqing/knowledge/manifest。

## 4. Embedding 方案评估

### 当前实现和影响

- Python 客服本地 RAG 使用 512 维字符 n-gram 哈希向量加词面重合分；它不是经过训练的语义模型，查询同义改写、跨语言表达时可能找不到相关片段。
- Dify 官方知识库的“高质量索引”支持语义向量检索，并可结合全文检索做混合召回；Dify 应用导出文件本身不能证明当前知识库实际选用了哪种索引和模型，需在 Dify 知识库设置页面核对。[Dify 索引与检索设置](https://docs.dify.ai/en/cloud/use-dify/knowledge/create-knowledge/setting-indexing-methods)
- Python 切片目前把向量按 512 个浮点数存储，反序列化也固定按 512 维校验。切换模型时必须重建全部向量，不能将旧哈希向量和新模型向量放在同一比较空间。

### 候选方案

| 方案 | 优点 | 限制 | 适合位置 |
| --- | --- | --- | --- |
| Dify 高质量知识索引 | Dify 已提供向量、全文和混合检索配置，客服 Agent 主路径接入简单。 | 只改善 Dify 的检索；不能自动提升 Python 本地 RAG 兜底。当前索引模式与模型需要在 Dify 页面确认。 | 客服 Agent 主路径 |
| BGE-small-zh-v1.5 | 中文检索模型，24M 参数，模型权重约 95.8 MB，512 维；更适合当前中文资料和 CPU 试运行。[BGE-small-zh-v1.5 模型卡](https://huggingface.co/BAAI/bge-small-zh-v1.5) | 主要面向中文；跨语言中德/英文语义检索能力不如多语言模型，最长文本能力也较小。 | Python 本地兜底的首选小模型试点 |
| BGE-M3 | 支持 100 多种语言、最长 8,192 tokens、1024 维；无需把用户查询发送给外部 Embedding API，适合需要中德/英文跨语言检索的场景。[BGE-M3 官方模型说明](https://huggingface.co/BAAI/bge-m3) | 模型约 2.27 GB、约 569M 参数；比当前需求大，需评估 CPU/GPU、内存、启动时间和服务维护。[FlagEmbedding 官方实现](https://github.com/FlagOpen/FlagEmbedding/blob/master/docs/source/bge/bge_m3.rst) | 小模型效果不足或有明确跨语言需求时再试 |
| 阿里云 text-embedding-v4 | OpenAI 兼容接口，中文及多语种支持，向量维度可配 64–2048、最长 8,192 tokens；接入速度快。[阿里云模型说明](https://help.aliyun.com/en/model-studio/embedding)、[同步 API](https://help.aliyun.com/en/model-studio/text-embedding-synchronous-api) | 需要单独 API Key、产生调用成本并依赖网络；文档片段和用户问题会发送到云端，须先确认数据处理许可。更换时仍需全量重建向量。 | 获准外发数据且本地算力不足时的备选 |

### 推荐和实施步骤

1. Dify 主路径继续使用独立的 Dify 知识库；先由操作人确认该知识库为高质量索引，并确认其 Embedding 模型与混合检索设置。
2. Python 兜底先用 BGE-small-zh-v1.5 做 CPU 小模型试点。当前电脑显示 31.2 GB 内存和 Ryzen 7 PRO 4750U；可尝试 CPU 推理，但仍需实测单条查询延迟和服务启动占用。截图没有显示 GPU 型号，因此不把 GPU 加速算作已具备。
3. 如果有较多英文/德文问题或小模型召回不够，再在同一测试集比较多语言模型 BGE-M3；若不达标且获准外发用户查询，再评估阿里云 text-embedding-v4。
4. 先构造 30–50 条有人工标注“应命中文档/切片”的问题集，覆盖同义问法、错别字、专业词、数字和中英/中德表达。对比哈希基线和候选模型的 Recall@3、MRR@5，并人工检查价格/签证类高风险问题是否召回到正确版本。
5. 数据库增加向量模型标识和维度元数据；影子重建所有知识切片的候选向量，检索新旧结果并行对比。验收后再切换索引；保留词面检索兜底和可回滚的旧索引。

**已完成审核、方案评估、默认日期纠正，并实现 BGE-small-zh-v1.5 的可选 CPU 接入和向量模型标记。当前运行配置仍默认为 hash；尚未安装可选依赖、下载模型、切换本地配置或重建真实知识库。下一步在 (s_py311) 安装可选依赖并启用 BGE，再用标注问题集比较哈希与小模型的召回和延迟。**
