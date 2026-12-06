# 原生候选包验收

候选分支只用于双端验收。所有产品修复在 Codex Cloud 完成，Windows 和 Mac 仅构建、运行及记录证据。两端必须使用交接报告中同一个完整提交 SHA；不要跟随浮动分支构建。候选保持应用版本 v2.35，不能覆盖已经公开的 v2.35 附件、tag 或更新清单。正式发布另走授权流程并使用更高补丁版本。

## 取得固定源码

在独立、干净目录检出交接报告的完整 SHA。已有未提交修改、真实候选人数据、浏览器登录和凭据的目录保留原样。

```sh
git rev-parse HEAD
git status --porcelain
```

输出必须分别等于候选 SHA 和空内容。没有远端候选分支时，可从交接的 Git bundle 导入，先执行 `git bundle verify <bundle>`，再 `git fetch <bundle> refs/heads/codex/macos-native-acceptance`，于新目录检出 `FETCH_HEAD`。

## 构建

使用 Python 3.12、独立 `pack_venv` 和候选源码自带的 `build.py`；不要使用正式 Release 工作流。依赖安装使用项目清单，验收构建可固定 `PyInstaller==6.20.0`，同时保存 `pip freeze`。构建本身不创建 tag、不上传附件。

macOS：

```sh
python3 -m venv pack_venv
pack_venv/bin/python -m pip install -r requirements.txt -r requirements-release.txt PyInstaller==6.20.0
pack_venv/bin/python build.py --force-build
shasum -a 256 dist/BOSS_ResumeFilter_mac.zip dist/BOSS_ResumeFilter.dmg
```

Windows PowerShell：

```powershell
py -3.12 -m venv pack_venv
pack_venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-release.txt PyInstaller==6.20.0
pack_venv\Scripts\python.exe build.py --force-build
Get-FileHash dist\BOSS_ResumeFilter.exe -Algorithm SHA256
```

保存构建日志、完整源码 SHA、系统/架构、Python 和依赖版本、文件大小及 SHA256。Mac 的两个 bundle 版本字段应为 `2.35.0`，应用内仍显示 v2.35。版本字段通过生成的 spec 在 PyInstaller 签名前写入，不能在签名后直接修改 Info.plist。

```sh
plutil -p dist/BOSS_ResumeFilter.app/Contents/Info.plist
codesign --verify --deep --strict --verbose=2 dist/BOSS_ResumeFilter.app
codesign -dv --verbose=4 dist/BOSS_ResumeFilter.app
spctl --assess --type execute --verbose=4 dist/BOSS_ResumeFilter.app
xcrun stapler validate dist/BOSS_ResumeFilter.app
```

签名、公证和 Gatekeeper 是独立验收项。当前没有配置 Apple Developer ID 或公证凭证；ad hoc 构建不能作为受信任分发通过的证据。若 Gatekeeper 阻止启动，记录原始结果并停止该安装入口，不执行移除 quarantine、关闭 Gatekeeper 或修改系统安全设置。Cloud 不具备 macOS 原生打包能力。

## 双端清单

使用隔离的系统测试账户或专用验收环境，所有输入仅来自仓库的合成样例。不得复制真实模型令牌、候选人或浏览器 profile。Mac 使用 Finder 从候选 DMG 安装后的正常应用入口；Windows 双击候选 EXE。源码 GUI 测试与正式包测试分开记录。

| 项目 | 操作与预期 | 必存证据 |
| --- | --- | --- |
| 安装与版本 | Windows EXE 正常打开；Mac Finder 版本为 2.35.0，应用显示 v2.35 | 产物 SHA256、版本截图、启动结果 |
| Codex 发现 | Mac GUI「系统设置 → Codex」刷新；PATH 中有效 CLI 优先，否则识别 `/Applications` 或 `~/Applications` 下 ChatGPT/Codex 官方 bundle 内的可执行 CLI | 发现路径、CLI 版本、兼容状态；不要记录令牌 |
| CLI 路径 | 覆盖 `Contents/Resources/codex-cli/bin/codex`、嵌套 `codex-cli/CodexCLI.app/Contents/MacOS/codex`、`Contents/Resources/CodexCLI.app/Contents/MacOS/codex` 和旧版 `Contents/Resources/codex`；Windows 保留 Store 和 PATH 路径 | 实际安装路径与状态 |
| CLI 兼容性 | 路径找到不代表调用可用，继续核对已有兼容性检查和本机 ChatGPT 登录状态；合成连接调用不得静默回退其他服务 | 状态截图、合成测试结果 |
| 合成简历 | 按[试筛教程](resume-screening-demo.md)建立岗位并批量导入 | 林 81 强烈推荐、陈 75 待复核、周参考 75 经验不符；2 通过、1 未通过 |
| 去重 | 同岗位再次导入同三份简历 | 跳过 3 人，库内仍 3 人 |
| 复核 | 在复核工作台确认陈样例通过 | 分数不变，复核状态保存 |
| Excel | 导出「外部导入」当前结果，用 Excel/兼容读取器打开 | 三人均在，评分及复核信息一致 |
| 淘汰参考分 | 查看周样例的 Excel 记录 | 实际匹配分 0、参考匹配分 75，参考分说明不含 AI 调整且不改变淘汰结论；统计平均分仍使用实际分 |
| 评估后复核 | 保持复核窗口打开，再完成合成 AI 评估 | 当前人、顺序和资料视图保留，评分、评估理由及操作自动刷新；从首页打开的复核窗口也适用 |
| 重启 | 正常退出后从同一原生入口重新打开 | 三人、岗位及复核状态保留 |
| 安全分发 | Mac 检查签名、公证及 Gatekeeper | 单独标明通过/失败/缺凭证受阻，不能以源码测试替代 |

远程点击没有触发操作时，先核实窗口焦点、控件状态及人工本地操作结果，不能仅据此判定产品缺陷。

## 数据目录与升级迁移（最终整合候选）

在隔离测试账户或专用环境进行以下验证；不读取、复制或更改真实业务目录、系统凭据或浏览器登录资料。旧版合成目录与候选目录分开，记录迁移前后文件清单、大小和 SHA256。

- Windows 默认 `%LOCALAPPDATA%\BOSS_ResumeFilter`，macOS 默认 `~/Library/Application Support/BOSS_ResumeFilter/`。首次从原生入口启动后检查实际路径及程序目录没有新增业务数据。
- 升级时从旧 EXE 相邻目录、Mac 旧 .app 父目录（另测 `~/.boss-resume-filter` 回退目录）识别旧业务数据；复制配置、候选人、联系清单、受管简历、Excel、备份并校验，源保留。重启后无重复迁移。存在多份旧目录时不自动合并；目标非空、旧事务未完成或复制失败时不覆盖原数据。
- 系统设置「数据备份与恢复」显示当前路径；点击「打开数据目录」核对 Explorer/Finder。选择新空目录、取消应无变化；确认后当前会话不切换，退出应用与其启动的 Chrome，重新启动后迁移并确认路径、业务数据及源文件。不可写或目标冲突时核对错误提示和原目录仍可用。
- 迁移/切换后确认实际候选、简历引用、备份和 Excel 可读，周样例实际0/参考75，复核详情及导出解释明确经验不足（要求3年、实际1年）；普通候选的实际条件说明保留。验证一次真实进程重启，不重复无关功能。
- Windows 更新缓存与独立更新助手需使用实际数据目录，旧程序替换仍定位应用文件。只用隔离合成更新验证，不进行真实正式更新；Mac 同版本误报和 ZIP 完整校验逻辑保持。

## 更新回归

下载校验仍使用 `assets.macos.sha256`（ZIP）和 size。Mac 同版本内容检查只接受可选 `assets.macos.executable_sha256`，它必须对应发布 ZIP 内的 `.app/Contents/MacOS/BOSS_ResumeFilter`。本机构建元数据读取 ZIP 中的这一文件并单独计算摘要；仅有远端 ZIP digest 的旧清单保持兼容，不猜测主程序身份，也不额外下载整包来推测。

同版本、相同主程序摘要不得提示；明确主程序摘要不同才提示内容更新；旧清单只有 ZIP 摘要时不得误报。较高 Mac 版本正常提示并继续验证 ZIP 完整性。Windows 仍以 EXE 对 EXE 比较，同版本真正变化必须提示。可使用隔离测试运行：

```sh
python tests/run_unit_tests.py
python tests/test_import.py
python tests/manual/verify_native_candidate.py
```

最后一条启动真实 Tk 源码 GUI，复制源文件和公开模板到临时目录，验证导入对话框、去重、人工复核、Excel 和重新打开；Linux 需要可用显示（可使用独立 Xvfb）。它使用合成数据、禁止网络、不读取真实凭据，不能替代 EXE/DMG 原生验收。全量回归中的平台模拟测试不启动 Word 或 PowerShell。

Mac 的官方 DMG 构建使用 UDZO 格式，产物非空且 `hdiutil verify` 成功后才报告完成；失败不能用诊断镜像替代正式候选。`tests/manual/verify_codex_subscription.py --live` 会使用本机已登录订阅，合成证书图的中文字体按 Windows/macOS/Linux 选择；Windows 保留原有 WINDIR 字体路径，Mac 不依赖 WINDIR。没有中文字体时明确停止，不用缺字图继续测试。

### v2.36 起的最终包身份

原生验收改为下载同一次成功的候选 Actions run 产物，按随附 runtime manifest 核验源码 SHA、tree、平台运行时、每个文件 size/SHA256。候选的实际 EXE、独立证书工具、DMG 中安装的 App、同源 ZIP 均明确归属本次 run；不得以另一次本机构建的摘要代替。上一轮未变的业务证据沿用，最终包只做实际启动、滚动/弹窗定向和受影响的迁移路径核对。Mac 触控板及压力复验尚未完成时不得标为通过。

正式暂存阶段必须复用已验证候选 run，同一 tree 和相同字节；公开前以 Draft 实际摘要再次核对原生凭证。若同版本任一附件变更，原生凭证失效。

### v2.37 独立学历核验助手 Mac 首版专项

同一个候选 run 必须包含六个正式文件：两个 Windows EXE，及 BOSS、学历核验助手各自的 Mac ZIP 和 DMG。独立学历工具 Mac 安装包只支持 arm64；运行时与 BOSS 锁定配置一致。实际包身份通过 runtime 清单记录，验收凭证必须覆盖对应平台全部文件，不可用不同 run 或本机构建替代。

- Windows：原有独立助手 EXE 启动、合成配置及截图偏好重启保留，PDF/图片导入预览、模型配置路径和合成图识别；仅针对本次共享代码变化检查 BOSS 启动与原有数据路径。
- Mac：从正式 DMG 安装独立 `EducationCertificateTool.app`（同时核对同 run ZIP 摘要），Finder 版本 2.37.0 与独立 Bundle ID，实际 Tcl/Tk 9.0.4；两页布局、滚动和长路径、中文文件名、图片/带文字 PDF/扫描多页 PDF 的导入预览与翻页。
- 隔离：独立 `~/Library/Application Support/EducationCertificateTool/` 的非敏感配置、偏好、日志和重启；与 BOSS 同时运行不混用数据或浏览器会话。系统钥匙串只使用专门的合成测试服务，禁止读取真实 API Key；本机订阅若已有授权，用合成图验证，不发送真实证书。
- 核验结果截图与浏览器连接只使用授权测试页面或模拟页面，不提交真实个人信息。用隔离数据记录结果，关闭重开验证配置不丢失。
- ZIP/DMG 必须经摘要校验。签名为 ad hoc 且未公证时，记录 Gatekeeper 及分发限制；不得伪造公证或通过修改系统安全设置避开限制。

完成后把实际运行时、文件 size/SHA256、候选提交、操作与结果、未测事项写入原生验收凭证。仅 Cloud 自动测试通过不代表原生安装包验收通过。
