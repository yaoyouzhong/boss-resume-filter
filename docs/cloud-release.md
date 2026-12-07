# Cloud 发布工具与冻结产品

发布工具在独立工具 worktree 运行；产品 worktree、候选提交、原生验收记录和 CI 原包是独立输入。独立工具改进通过面向当前 `master` 的 PR 审阅，可供后续版本复用；执行恢复时不得修改冻结产品基线。不要把工具源码复制进冻结产品树，不运行会自动规范化 README 的候选准备流程，不重新构建或扩大原生验收的通过范围。

## 发布身份与最小权限

GitHub 使用本 Cloud 会话现有的官方仓库连接或合法 `gh` 登录。发布需要目标仓库写入权限以及 Actions 工作流 dispatch、读取候选 run/Artifacts 和 Release 所需权限。只读 Actions API 成功不能证明细粒度 token 的 Actions 写入范围；实际调度仍由正常正式发布入口执行并验证，禁止创建测试 tag、Release 或空工作流来探测权限。

Gitee 使用有权管理目标仓库 Release、附件和 tag 的账号，在 [Gitee 官方私人令牌设置](https://gitee.com/profile/personal_access_tokens) 创建专用于本次发布环境的授权，选择 `projects` 仓库权限。账号本身也必须有目标仓库的写入/管理权限；令牌不会提升账号权限。本任务不管理 hook、issue、用户资料或其他仓库设置，不要求相应权限。范围及接口以 [Gitee 官方 OAuth 文档](https://gitee.com/api/v5/oauth_doc) 和 [官方 OpenAPI](https://gitee.com/api/v5/swagger) 为准。

只把新授权绑定为运行环境的 secret 环境变量 `GITEE_TOKEN`。不要把值发到聊天、放进命令行、仓库、`.env`、发布状态文件或 Git URL，也不要从另一台电脑读取、复制或迁移已有个人凭据。GitHub Actions 不保存 `GITEE_TOKEN`，Gitee 大文件镜像由唯一的 Cloud 发布执行方完成。

## Cloud 官方配置入口

在 **Settings → Codex Cloud → Personal vault → Add** 中选择 **Type: Environment variable**，Key 为 `GITEE_TOKEN`，Value 由用户在设置界面填写，Applies to 选择本次环境。再在环境配置的 **Environment variables → Manage** 中绑定该 vault 条目。只保存 vault 值但没有环境请求/绑定不会传给任务；不要把令牌写进普通配置文本或 setup 命令。本工具需要原生 Git Basic 认证，因此不能使用只在 HTTPS 代理替换、程序仅获得占位符的 HTTP/Network secret 类型。

当前 Cloud 聊天提供 **Environment → Cloud → Edit → Apply to this chat** 时，可按界面把绑定应用到当前机器。否则在 **Settings → Codex Cloud → Environments** 编辑所用环境配置，保存并 Republish，再从更新环境启动会话。操作入口与传递规则见 [OpenAI 官方 Cloud 环境说明](https://learn.chatgpt.com/docs/environments/cloud-environments)。有效、包含 `projects` 且账号有仓库写权限的现有令牌可以由用户自行在 vault 填入；GitHub Actions 已保存的 Secret 不能回显取回，也不会自动传入 Cloud。

当前聊天的环境设置变更只作用于当前机器；可复用配置需要另行 Promote/Publish。其他已运行会话不会自动获得新版本。设置保存后，先核对 `environment_status` 的实例 ID、当前 observation、已生效 revision 和 secret readiness，再用新进程重新预检。不因设置页面已保存就声称授权可用。若配置入口不提供 secret 环境变量注入，先停在授权阻塞阶段，不能用网络放行规则替代认证。

网络策略须允许 GitHub API/仓库、Actions 的实际 Artifact 重定向下载域和 Gitee API/仓库及其附件传输域。沿用环境代理和 CA 配置，保持 TLS 校验；只读可达性与写入授权分别核验。

用户已明确允许以后云端发布的 Gitee 沿用环境现有代理，不再逐次询问。冻结发布入口默认 `--gitee-network environment`，GitHub/Gitee 共用既有环境网络和 CA；不修改 DNS、代理地址、`NO_PROXY` 或 TLS 校验。国内本机如需直连，可显式选择 `--gitee-network direct`；其他底层入口可用 `BOSS_RELEASE_GITEE_NETWORK=environment` 选择相同路径。不因为 Gitee 是国内站点就强制云端绕过代理。API、Git、附件上传和下载必须使用同一已验证路径。

Git 读取和推送都复用本进程内的 Gitee 身份，避免把匿名 Git 的拒绝误判为令牌不可用；授权头不写入磁盘或 argv。PR 查询兼容当前实测的 gh 2.46：只向 `gh pr view --json` 请求其支持字段，再从 REST 获取 base SHA；两次快照必须具有相同 PR/head/base 分支和状态，保留目标 master 变化门禁。Squash 通过临时 body 文件保留 PR 正文并显式带入所需 Codex 尾注，合并后仍复核实际提交 tree 和尾注。

gh 2.46 的 Release JSON 会丢弃服务实际返回的附件 digest，Draft 的按 tag REST 查询也可能返回 404。工具从 `gh release view --json apiUrl` 取得实际 Release ID，再读取该 Release 的 REST 对象，核对仓库、ID、tag 和附件集合；SHA256 只采用真实服务 digest，不从本地文件或 latest.json 补造。暂存后中断沿用同一正式 run/Draft 续跑，不重新调度或上传。

## 无远端写入预检

发布环境与产品构建的 `pack_venv` 分开。工具 checkout 中先创建不包含系统 site-packages 的环境并只安装发布依赖：

```sh
python3 -m venv .release_venv
.release_venv/bin/python -m pip install -r requirements-release.txt
.release_venv/bin/python -m pip check
```

Linux/macOS 解释器为 `.release_venv/bin/python`，Windows 为 `.release_venv/Scripts/python.exe`。上述是冻结恢复的最小依赖；运行正常 `release_flow.py` 或候选准备等完整门禁时，还需要在同一隔离发布环境安装 `requirements.txt` 并满足 Tcl/Tk 运行库检查。`pyvenv.cfg` 必须为 `include-system-site-packages = false`。不要创建假 Windows 路径、修改平台标识，或为运行发布工具安装/改变产品构建依赖。

在该隔离发布解释器中执行：

```sh
.release_venv/bin/python scripts/release_access.py \
  --cwd /workspace/product-worktree \
  --repo yaoyouzhong/boss-resume-filter \
  --candidate-run-id <已批准候选 run ID>
```

此入口只执行 GET，输出固定字段与阻塞代码，不输出原始 API 内容、请求头、服务异常正文或签名下载地址。它核对 GitHub 当前身份、仓库权限、Actions 读取及指定成功 run 的两组未过期 Artifact 元数据。实际六个文件的 size/SHA256 由冻结发布入口的缓存与验收绑定门禁另行核验。

Gitee 的 `/user` 身份读取是可选项；如果它要求额外 `user_info` 范围，不为预检强制增加无关权限。仓库返回的明确写权限、与当前身份匹配的成员权限，或 `projects` 范围的认证 `/user/repos?affiliation=owner` 结果可以提供权限证据。公开仓库 HTTP 200、公开的 `owner` 字段或匿名 `git ls-remote` 成功都不能作为发布授权证据。接口没有返回足够证据时，结果为 `gitee_repository_write_unverified`，停止正式发布并核对官方授权配置。

`ok: true` 只表示这些可只读验证的前置条件通过；`actions_write_verified: false` 和 `artifact_bytes_verified: false` 明确保留未验证能力。正式入口仍须遵守真实候选 SHA/tree、PR/base、内容凭证、六包、实际 Draft 正式提交与原生验收范围的全部门禁，不因预检结果放宽任何检查。

## 故障恢复边界

同一版本只使用一个发布执行方和一份有来源的事务记录。恢复时重新核对远端已发生操作的后置条件，不手填“已完成”阶段，不从头重复 Squash、调度或上传。正式 Squash tree 必须等于冻结候选 tree，正式验收凭证必须从实际 Draft 模板与原始验收证据逐项比对后绑定；不能把候选 SHA 直接改名为正式提交。

六包缓存可复用的条件是文件名集合、每件 size/SHA256、runtime manifest、候选 run 和源码 tree 全部匹配；未知文件、缺件、损坏、路径越界或跨 run 混用立即停止。GitHub 已公开之后不得回滚公开状态，只能使用既有事务续跑 Gitee、`latest.json` 与公开验收。任何授权或网络失败都保留最后可验证阶段，禁止通过伪造状态、修改候选或重新构建绕过。

## 独立工具操作冻结候选

产品 worktree 保持冻结候选，工具 worktree 使用其自己的 `.release_venv`。`--product-root` 显式指定产品；工具模块始终从工具 checkout 加载，Git、版本/文案、锁定运行时和缓存读取产品目录。不得将工具分支的 HEAD 当作发布提交。

已有验收文件作为只读输入提供。先取得原候选 run 的 `windows-release` 与 `macos-release`，把六件原包及两份 runtime manifest 放入独立的平铺缓存目录。原生 `gh run download` 若受 Artifact 存储重定向限制，可以用合法 GitHub 连接器下载同一 Artifact，在 Cloud 本机展开；必须保留相同 run/Artifact 身份并通过全部 manifest 和字节门禁，不能换另一次构建。不要输出临时签名下载地址。

以下为历史 v2.37 实测只读命令，供对照实际输入身份。v2.37 已正式发布并验收成功，不要重新执行这次发布。后续版本使用新版本真实凭证、提交和 run，不能沿用这些历史参数：

```sh
.release_venv/bin/python scripts/release_frozen.py \
  --product-root /workspace/v237-product \
  --version 2.37 --pr 111 \
  --candidate-sha bfd46b80acc2f48c2499c57890b23f0c7ad44fdc \
  --source-tree 783b858e352f1a292382cdd1cd8b03b18ad0a737 \
  --base-sha 4ea9a5ef7313eb576cc998cff7e0e26715ca8866 \
  --candidate-run-id 47645612324 \
  --approved-content-sha 8adc4095c393d86f616f1d9e0b7911c98f7ec537b3b948424007e72c4823879f \
  --candidate-receipt /workspace/release-evidence/approved-candidate.json \
  --cache /workspace/v237-originals \
  --report /workspace/release-evidence/cloud-preflight.json
```

后续尚未发布的版本，必须取得对应内容及原生验收范围的正式发布授权，且全部预检通过后，才可为该版本的命令增加 `--execute --authorization "确认正式发布 vX.Y"`。运行时重新验证全部证据；缺 Gitee 授权不能先合并、创建 tag 或暂存 Release。正式调度始终传入原 `candidate_run_id`，不存在重新构建路径。

恢复入口不调用候选准备或 README 规范化。它验证真实 PR、成功候选 run、内容凭证、六包及双远端基线，授权后原 PR Squash；只有正式提交 tree 与候选完全一致才能继续。原生验收从实际 Draft 模板、正式 run/tag 和六件实际附件重验身份后复用，保留原始通过范围、限制与用户接受信息，不把未测项目标为通过。

新恢复日志位于产品已忽略的 `dist/release-recovery/state.json`，发布锁位于 Git common-dir，覆盖同仓库的多个 worktree，由操作系统管理，进程退出即释放；该日志是本入口实际观察的记录，不替代或伪造旧 `.release_flow_state.json`。此锁不覆盖另一台机器或另一独立 clone；每次仅允许选定的唯一发布执行方写远程，其他执行方保持只读。同时保留正常驱动 `.release_state.json`、原 pending 模板、正式绑定凭证及六包缓存。每次续跑重新读取服务后置条件，不凭日志跳过门禁。若 GitHub 已公开，只有重新验证现有正式凭证与原模板后才续跑 Gitee。

工作流 POST 之前持久化 `dist/release-recovery/dispatch-vX.Y.json` 请求意图。响应不确定时仅有界读取服务 run 列表，不自动重复调度；跨进程续跑也先观察已提交请求。只有明确未执行的拒绝才允许后续独立重试。若发现多个新匹配 run，停车核实，不能任选一个。`latest.json` 已推 GitHub 而 Gitee 尚未同步时，仅在正式验收、公开 Release、Gitee tag/六附件和完整规范清单均重验一致、master 无分叉时快进同步既有提交。

本入口保留候选和来源分支，不猜测丢失的旧阶段分支清理名单。发布成功后应按原已批准且重新验证的清理计划另行收尾；不得删除用户 worktree。v2.37 的历史工具 PR #112 基于旧候选，仅作为原发布证据；后续合并工具应使用当前 master 基线的独立 PR，不移动公开 tag。

## 工具验证

```sh
.release_venv/bin/python -m pip check
.release_venv/bin/python scripts/run_release_tool_tests.py
.release_venv/bin/python -m ruff check build.py scripts tests/unit --select F821
git diff --check
```

工具套件会阻止未模拟的网络访问、服务 CLI、远程 Git 和安装包构建。工具 PR 的独立检查在 Linux 与 Windows 运行，不依赖产品 GUI 构建环境；正式发布仍须遵守冻结产品工作流的既有严格门禁。
