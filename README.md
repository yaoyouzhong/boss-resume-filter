> **[进入产品主页](https://yaoyouzhong.github.io/boss-resume-filter/)**

<h1 align="center">BOSS 简历筛选器</h1>

**面向招聘团队的开源 AI 简历筛选工具，支持 Windows 和 macOS。** 筛选 BOSS 直聘推荐候选人，或批量导入 PDF、Word 等简历。通过岗位规则初筛，按需使用 AI 辅助评估，再由招聘人员复核。数据默认保存在本机。

**[下载 Windows 版](https://github.com/yaoyouzhong/boss-resume-filter/releases/latest/download/BOSS_ResumeFilter.exe) · [下载 macOS 版](https://github.com/yaoyouzhong/boss-resume-filter/releases/latest/download/BOSS_ResumeFilter.dmg)** · [Gitee 镜像](https://gitee.com/yaoyouzhong/boss-resume-filter/releases)

**[用三份合成简历试筛](docs/resume-screening-demo.md)** · [看 56 秒演示](https://yaoyouzhong.github.io/boss-resume-filter/#demo) · [图文手册](docs/BOSS招聘系统操作说明-图文版.md)

> 当前发布版本：v2.36 应用数据目录与双端稳定性优化（版本号 v2.36）

**English.** BOSS Resume Filter is an open-source, local-first resume screening desktop app for recruiters on Windows and macOS. It supports screening recommended candidates from BOSS Zhipin, batch PDF and Word resume import, rule-based scoring, optional AI assessment, and human review. The [sample screening walkthrough](docs/resume-screening-demo.md) uses synthetic resumes and runs without a BOSS Zhipin account or AI credentials. [Latest release](https://github.com/yaoyouzhong/boss-resume-filter/releases/latest)

## 56 秒了解 BOSS 简历筛选器

[![BOSS 简历筛选器宣传视频封面：省时省力，更快、更准地筛选候选人；点击播放](docs/assets/product-overview/poster.jpg)](https://yaoyouzhong.github.io/boss-resume-filter/#demo)

<p align="center">
  <a href="https://yaoyouzhong.github.io/boss-resume-filter/#demo">点击封面或此处播放</a>
  · <a href="docs/assets/product-overview/boss-product-overview.mp4?raw=1">下载高清 MP4</a>
  · <sub>1080p · 演示数据 · 静音也可阅读</sub>
</p>

> **使用边界**：本项目不是 BOSS 直聘官方工具。浏览器自动化、候选人信息读取和联系功能可能触发平台风控、限流或账号限制；使用前请阅读完整的 [使用声明](DISCLAIMER.md)。

## 一个完整的招聘处理流程

| 1. 配置岗位 | 2. 获取候选人 | 3. 筛选评估 | 4. 复核联系 | 5. 跟进复盘 |
|---|---|---|---|---|
| 解析招聘需求，检查条件冲突与遗漏 | 获取 BOSS 推荐候选人，或导入猎头、内推等外部简历 | 根据硬条件和技能权重评分，可选 AI 辅助评估 | 人工处理待复核候选人，确认联系清单和发送结果 | 维护回复、约面与下次跟进，查看岗位效果和统计 |

候选人只进入当前最高优先级的一项待办，筛选结论、复核状态和沟通状态分开记录。规则或 AI 证据不足时转人工确认，不用模糊结果替代招聘判断。

## 核心能力

| 能力 | 说明 |
|---|---|
| **BOSS 推荐筛选** | 自动滚动读取 BOSS 推荐候选人，按岗位要求筛选，减少逐份浏览与重复操作 |
| **可解释筛选** | 综合经验、学历、年龄、性别、薪资、地点、必要条件和技能权重评分，保留分数拆解与关键词证据 |
| **AI 辅助判断** | 可选增强岗位解析、候选人画像和简历评估；AI 只提供辅助证据，冲突或信息不足时进入人工复核 |
| **复核与联系工作台** | 连续处理待复核候选人，发送前确认联系清单；支持暂停、失败重试和发送结果人工核实 |
| **待办、跟进与复盘** | 统一管理待核实、待复核、待联系和到期跟进，记录合适、误推、误杀等反馈并按岗位复盘 |
| **外部简历导入** | 支持批量导入 PDF、DOCX、旧版 DOC、TXT、MD、RTF 和 HTML 简历，纳入同一岗位筛选与复核 |
| **数据与证书核验** | 提供 Excel 导出、备份恢复、简历存储体检、脱敏诊断，以及学历与学位证书识别、学信网查询和结果截图 |

数据默认保存在本机。启用 AI 相关能力时，界面会显示所用模型和发送范围；API Key 保存在系统安全凭据中，不写入候选人数据文件。

![本地优先的数据流：默认在本机解析、筛选和保存，外部 AI 服务仅在用户开启后调用](diagram/local-first-data-flow/local-first-data-flow.svg)

实线表示默认本机处理路径，虚线表示用户主动开启的可选 AI 路径。完整的数据边界、凭据和漏洞报告说明见 [安全策略](SECURITY.md)。

## 三分钟开始使用

### 下载安装包

普通用户不需要安装 Python。

| 平台 | 下载与启动 |
|---|---|
| **Windows** | 下载 [BOSS_ResumeFilter.exe](https://github.com/yaoyouzhong/boss-resume-filter/releases/latest/download/BOSS_ResumeFilter.exe)，双击启动 |
| **Windows 独立证书核验** | 只需学历与学位核验时，下载 [EducationCertificateTool.exe](https://github.com/yaoyouzhong/boss-resume-filter/releases/latest/download/EducationCertificateTool.exe)，双击启动 |
| **macOS** | 下载 [BOSS_ResumeFilter.dmg](https://github.com/yaoyouzhong/boss-resume-filter/releases/latest/download/BOSS_ResumeFilter.dmg)，将 App 拖入 Applications；首次打开时右键选择「打开」 |
| **国内镜像** | GitHub 下载较慢时，使用 [Gitee Release](https://gitee.com/yaoyouzhong/boss-resume-filter/releases) |

### 选择简历来源

**导入本地简历**：在「岗位配置」新建并保存岗位，再从首页「常用工作 → 导入外部候选人」选择简历并指定岗位。只做规则筛选时，无需连接 Chrome、登录 BOSS 直聘或配置 AI。可以先完成[合成简历试筛](docs/resume-screening-demo.md)。

**筛选 BOSS 直聘推荐候选人**：

1. 登录 BOSS 直聘，并让程序连接 Chrome。
2. 新建岗位，粘贴招聘需求并核对筛选条件。
3. 如需 AI 辅助评估或证书识别，在「系统设置」中选择 API 服务或 Codex 本机订阅，并测试模型。
4. 回到首页选择岗位，点击「开始筛选」。

运行结果可在「筛选结果」中复核、联系和导出，在「数据统计」中查看岗位效果。程序启动后会自动检查更新。

**使用 Codex 订阅**：额外安装本机官方 Codex CLI，选择“Codex（本机订阅）”，使用 ChatGPT 登录后选择并保存模型，无需填写 API Key。登录成功和模型列表不代表实际可用，需通过“测试连接”核验连接与图片能力。BOSS 与独立证书核验助手共用本机登录，各自保存模型选择。完整的安装、首次配置和排障步骤见[安装使用说明](DEPLOYMENT.md)。

<details>
<summary><strong>源码运行与命令行用法</strong></summary>

源码运行适合开发、调试或批量任务：

```bash
cd boss-resume-filter
pip install -r requirements.txt
python gui_main.py
```

常用命令：

```bash
# 自动筛选并联系推荐及以上候选人
python bossmaster.py --greet

# 指定岗位
python bossmaster.py --job "高级 Java 工程师" --greet

# 只联系强烈推荐候选人
python bossmaster.py --greet --greet-level strong

# 启用 AI 辅助评估
python bossmaster.py --greet --ai-eval
```

独立运行学历与学位证书核验助手：

```bash
python education_tool.py
```

首次运行会进入“模型配置”，可选择 API 服务或 Codex 本机订阅。独立工具与 BOSS 主程序共用现行学历与学位核验能力和本机 Codex 登录，但分别保存模型与截图偏好；API Key 保存在当前用户的系统凭据中，不写入配置文件或可执行文件。详细步骤见 [独立学历与学位证书核验助手操作说明](docs/education-tool-manual.md)。

运行中按 `Ctrl+C` 会保存当前进度；下次运行会跳过已经联系的候选人。

</details>

## 界面预览

首页和筛选结果直接展示，其余模块可展开查看。

### 首页

![首页招聘工作台与待办概览](docs/assets/user-guide/01-home.png)

### 岗位配置

<details>
<summary>查看岗位要求与筛选规则</summary>

![岗位要求与筛选规则配置](docs/assets/user-guide/02-job-config-full.png)

</details>

### 运行控制

<details>
<summary>查看筛选参数与运行进度</summary>

![运行控制与筛选参数](docs/assets/user-guide/04-run-full.png)

</details>

### 筛选结果

![筛选结果与候选人操作](docs/assets/user-guide/05-results.png)

### 学历核验

<details>
<summary>查看证书识别与核验流程</summary>

![毕业证识别与学历核验](docs/assets/user-guide/09-education.png)

</details>

### 数据统计

<details>
<summary>查看岗位筛选成效与统计</summary>

![数据统计与岗位筛选成效](docs/assets/user-guide/06-stats.png)

</details>

### 系统设置

<details>
<summary>查看 Codex 订阅登录与模型配置</summary>

![Codex 本机订阅的登录、模型选择与连接测试](docs/assets/user-guide/03-codex-subscription.png)

</details>

更多页面和完整操作步骤见 [图文使用手册](docs/BOSS招聘系统操作说明-图文版.md)。

## 筛选与联系原则

- **硬条件先行**：学历、经验、年龄、性别、薪资、地点和必要条件不满足时直接淘汰；信息不足时转人工确认。
- **技能评分可解释**：基础分、技能匹配、经验超额和学历档次共同形成规则分，并保留评分拆解。
- **AI 不覆盖明确硬条件**：AI 可在规则分基础上提供有限调整和理由，但不能把明确不符合岗位要求的候选人改为通过。
- **联系前再次确认**：图形界面先生成联系清单，人工确认后发送；无法确认发送成功时进入待核实，不记录为已联系。
- **重复执行可恢复**：候选人与岗位组合去重，保留已有反馈、跟进、屏蔽和沟通状态。

推荐等级默认按规则分划分：强烈推荐 `75–100`、推荐 `65–74`、待定 `55–64`。详细字段、评分口径和联系状态以程序界面及 [图文使用手册](docs/BOSS招聘系统操作说明-图文版.md) 为准。

## 数据安全与运行要求

- 筛选 BOSS 直聘推荐候选人需要安装 Chrome，并保持 BOSS 账号已登录。
- 候选人数据和受管简历保存在本机，不应提交到 Git。
- 建议通过「系统设置」定期导出统一备份；备份 ZIP 当前不加密，应保存到受控目录。
- API Key 按模型服务与接入地址分别保存在 Windows DPAPI 或 macOS Keychain 中。
- 发送候选人信息、简历或证书图片给第三方 AI 前，应先确认界面显示的模型和发送范围。

## 文档导航

| 文档 | 内容 |
|---|---|
| [图文使用手册](docs/BOSS招聘系统操作说明-图文版.md) | 首页、岗位配置、模型配置、运行、结果复核、学历核验和统计的完整操作 |
| [更新记录](CHANGELOG.md) | 全部公开版本的功能和体验变化 |
| [使用声明](DISCLAIMER.md) | 平台风控、账号、数据和使用责任边界 |
| [安全策略](SECURITY.md) | 漏洞私密报告渠道、脱敏要求和安全支持范围 |
| [安装使用说明](DEPLOYMENT.md) | 下载、首次配置、Codex 订阅、第一次筛选、证书核验与换机 |
| [打包指南](PACKAGING.md) | Windows 和 macOS 安装包构建 |
| [项目规范](AGENTS.md) | 模块职责、测试要求和交付流程 |

常见问题见图文使用手册的[常见问题](docs/BOSS招聘系统操作说明-图文版.md#十四常见问题处理)部分。

## 最近版本

README 只保留最近三个版本的摘要；完整历史见 [CHANGELOG.md](CHANGELOG.md)。

### v2.36 应用数据目录与双端稳定性优化

**体验优化**
- **应用数据目录**：Windows 与 macOS 安装版将用户数据与程序文件分开保存，系统设置支持查看、打开和更改目录；升级时识别并校验复制旧数据，保留原目录。

**问题修复**
- **历史简历迁移**：升级或更改数据目录时保留历史受管简历关联及既有评估结果，长目录路径在确认提示中可完整查看。
- **macOS 滚动体验**：改善触控板滚动、弹窗滚动和页面切换的稳定性，不让弹窗滚动干扰背景页面。
- **macOS 本机订阅**：修复已安装 ChatGPT 或 Codex 应用时，未识别其中可用 Codex CLI 的问题。
- **macOS 升级提醒**：修复版本相同且没有明确内容变化时仍提示更新的问题，保留正常升级及下载校验。
- **导出与筛选说明**：Excel 分别展示实际匹配分和淘汰记录的规则参考分；复核详情与导出明确实际淘汰原因，参考分不含 AI 调整且不改变淘汰结论。
- **复核窗口**：AI 评估完成后同步更新已打开的候选人资料、评分和操作，无需关闭后重新打开。
- **统计刷新**：修复未打开统计页面时操作候选人产生的刷新异常，首次打开显示最新统计。

### v2.35 支持 Codex 本机订阅

**新增功能**
- **Codex 本机订阅**：支持使用本机 ChatGPT 登录接入 Codex，无需 API Key；可用于岗位解析、候选人与简历评估、简历画像及证书图片识别，并分别选择默认 AI 模型和学历核验模型。

**体验优化**
- **运行控制**：开始、停止、状态与进度固定显示，滚动查看日志时仍可操作；结束后保留结果摘要，并可直接进入筛选结果。
- **结果与统计**：汇总卡片等宽居中，筛选结果统计卡支持整块点击及键盘打开明细；数据统计补充反馈样本与岗位复盘说明。
- **页面与操作提示**：统一标题和按钮层级，岗位保存结果显示在操作旁，系统设置增加分区快速定位。
- **证书操作**：突出当前可执行步骤，支持通过键盘旋转预览，长提示随窗口宽度调整显示。
- **消息反馈**：错误和警告保留至关闭或被新消息替换，连续查看候选人提示时减少重复等待。

### v2.34 证书批量核验流程升级

<details>
<summary>展开更新详情</summary>

**新增功能**
- **分批验证与补交**：优先提交已就绪证书，待核对记录不再阻塞其他记录；核对完成后可继续补交，自动跳过已提交及已完成记录。
- **重复证书提醒**：按证书类型和编号提示疑似重复，保留记录供核对，修改或移除后自动更新提醒。
- **识别停止**：识别时可直接在第 1 步按钮停止本轮识别，保留已完成结果。

**体验优化**
- **关键信息优先识别**：优先识别学历与学位证书的姓名、编号和类型，学校、专业不清晰时留空，减少附属信息反复识别带来的等待。
- **人工复核与修改保护**：明确提示需要核对的关键信息，重新识别保留人工修正值，并提示差异。
- **识别等待控制**：显示识别阶段和耗时，限制单份证书的累计等待时间，超时后可人工填写或重新识别。
- **队列与流程操作**：支持 Ctrl+A 全选和所选记录批量识别、验证；简化三步按钮，识别提示统一中文并支持展开查看，优化操作区间距及截图提示。
- **连续核验与页面恢复**：多批提交复用同一 Chrome，长时间等待扫码时持续检查结果，短暂连接故障自动尝试恢复；页面关闭后可重新提交未完成记录。

**问题修复**
- **结果与证书对应**：加强结果页和截图的姓名、编号及证书类型检查，修改关键信息后解除旧页面关联，避免沿用不对应的结果。

</details>

### v2.33.3 及更早版本

> 完整版本历史见 [CHANGELOG.md](CHANGELOG.md)

## 开发与验证

稳定回归不依赖浏览器、网络、人工登录或真实岗位配置：

```bash
python tests/run_unit_tests.py
python tests/test_import.py
```

<details>
<summary><strong>项目结构</strong></summary>

```text
boss-resume-filter/
├── gui_main.py            # 图形界面主程序（v2.36）
├── gui_*_page.py          # 首页、配置、运行、结果、统计、设置、学历页面
├── gui_candidate_*.py     # 候选人查看、复核、待办、菜单与状态表单
├── gui_*_support.py       # 导航、滚动、输入、反馈、控件和布局支持
├── *_controller.py        # 候选人、联系、扫描、设置和浏览器动作编排
├── *_presenter.py         # 候选人、联系、运行和统计的展示转换
├── filtering.py           # 纯筛选规则
├── candidate_*.py         # 候选人流程、清理和一致性诊断
├── storage.py             # 候选人原子持久化
├── bossmaster.py          # BOSS 扫描、筛选、联系和导出主程序
├── tests/                 # 稳定回归、导入烟测与人工测试
├── scripts/               # PR、发布和辅助脚本
└── docs/                  # 用户说明与配套材料
```

完整模块边界以 [AGENTS.md](AGENTS.md) 为准。

</details>

## 项目与 License

项目由 yaoyouzhong 主导设计与开发，并使用 [Claude Code](https://www.anthropic.com/claude-code) 和 [OpenAI Codex](https://openai.com/codex/) 辅助实现、审查、测试与文档维护。

License：[MIT](LICENSE)
