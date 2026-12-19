# Git 分支规范迁移指南（全员必读）

> **适用对象**：全体 6 位成员。
> **一句话**：远端占位分支 `origin/feat` 已清理，全队统一迁移到规范分支 `feat/<名字>`；日常集成统一走 `dev`。
> **更新时间**：2026-12-18

---

## 一、目标分支拓扑

```text
master                 稳定/答辩线（阶段验收时由 dev 合入，不直接在上面开发）
  └── dev              日常集成线：公共底座 + 各人完成的模块，全队唯一联调基准
       ├── feat/junqin
       ├── feat/zenan
       ├── feat/lvqing
       ├── feat/wenhao
       ├── feat/junjie
       └── feat/qimei
```

| 分支 | 用途 | 规则 |
| :--- | :--- | :--- |
| `master` | 稳定版本、答辩演示 | 阶段验收时 `dev -> master`；日常不要直接推 |
| `dev` | 日常集成 | 个人分支完成后经 PR 合入；公共底座改动走短分支再合入 |
| `feat/<名字>` | 个人开发 | 从最新 `dev` 切出，只改自己名下目录 |

## 二、为什么要迁移

此前远端存在一个名叫 `feat` 的空分支（内容等同初始基线，无任何独有提交）。Git 的分支名本质是路径：`refs/heads/feat` 已存在，就无法再创建 `feat/xxx`，所以此前 `feat/junqin` 推送被 Gitee 拒绝，大家只好直接用人名建分支（齐镁还带了日期 `qimei_1217`），与 `TEAM_DEV_GUIDE.md` 约定的 `feat/<名字>` 不一致。

**现已删除 `origin/feat`，`feat/<名字>` 可以正常创建和推送。**

## 三、迁移对照表

| 成员 | 当前远端分支 | 目标分支 | 迁移状态（截至 2026-12-18） |
| :--- | :--- | :--- | :--- |
| 俊钦 | `junqin` | `feat/junqin` | 已迁移；旧 `junqin` 暂留作备份 |
| 杨泽楠 | `zenan`（领先基线 2 个提交） | `feat/zenan` | 待迁移（场景 B） |
| 吕庆 | `lvqing`（基线） | `feat/lvqing` | 待迁移（场景 A 或 B，见下） |
| 文浩 | `wenhao`（基线） | `feat/wenhao` | 待迁移（场景 A） |
| 俊杰 | `junjie`（基线） | `feat/junjie` | 待迁移（场景 A） |
| 齐镁 | `qimei_1217`（基线） | `feat/qimei` | 待迁移（场景 A） |

> 迁移期间请**保留旧分支作为备份**，确认新分支内容和运行无误后，再由本人自行删除旧分支。

## 四、迁移命令（复制即用，把 `<名字>` 换成自己的标识）

### 先做一次：清理本机旧引用

```bash
git fetch origin --prune
```

### 场景 A：本地没有未推送的新代码（只是占着分支名）

```bash
git fetch origin --prune
git checkout -b feat/<名字> origin/dev
git push -u origin feat/<名字>
```

### 场景 B：已有自己的提交（本地或远端旧分支上）

```bash
git fetch origin --prune
git checkout <旧分支名>              # 例如 zenan / lvqing
git checkout -b feat/<名字>          # 保留全部提交
git merge origin/dev                 # 接入最新公共底座，冲突在本地解决
git push -u origin feat/<名字>
```

合并时如果提示冲突，**只保留自己目录内的改动**；`backend/gateway/`、`backend/shared/`、`dify/junqin/M0-05_*`、`docs/` 下的公共文件以 `dev` 为准，不要覆盖。

### 常见报错

| 报错 | 原因 | 处理 |
| :--- | :--- | :--- |
| `cannot lock ref 'refs/remotes/origin/feat/...'` | 本机还残留旧的 `origin/feat` 引用 | `git fetch origin --prune`（或 `git remote prune origin`） |
| `refname conflict` | 同上，旧引用未清理 | 同上，清理后重试 |
| 推送被拒绝（non-fast-forward） | 远端分支已有别人没有的提交 | 先 `git pull --rebase origin feat/<名字>` 再推送，不要强推 |

## 五、迁移后的日常开发纪律

1. **开工先同步**：`git fetch origin` 后把 `origin/dev` 合入自己的分支，再开始写代码。
2. **只改自己的目录**：提交前 `git status` 确认全部文件都在自己名下目录（`backend/<名字>_service/`、`frontend/<名字>_web/`、`dify/<名字>/`）。
3. **完成后提 PR 合入 `dev`**：自测通过后发起 `feat/<名字> -> dev`，合入前简单看一眼有没有误改他人目录。
4. **公共底座单独走短分支**：改 `backend/shared/`、`backend/gateway/`、`docs/db_init.sql` 等公共内容时，从最新 `dev` 切一个专门的小分支，只放公共改动，合入 `dev` 后在群里通知大家同步。
5. **Commit 格式**：`<type>(<名字>): <描述>`，例如 `feat(junqin): add leave approval api`。
6. **不要提交** `.env`、密钥、个人 AI 工具配置（`.agent/*`、`.cursor/`、`.claude/`、`AGENTS.local.md` 等）。

## 六、需要大家注意的现状

- **`master` 上已有直接提交**：`3db4ce7`（2026-12-18 10:21，作者「杨生」，说明为「审计审核模块，多个是输入与信息抽取模块使用说明提交」），内容包含 `backend/zenan_service/`、`backend/lvqing_service/`、`dify/zenan/`、`sql/` 等，共 96 个文件。这些内容目前**不在 `dev` 上**，所以 `master` 与 `dev` 已经分叉。
- **建议的处理方式**：由相关同学（杨泽楠、吕庆）把各自内容放到各自的 `feat/<名字>` 分支，再经 PR 合入 `dev`；`master` 之后只接收 `dev` 的合并。这件事需要全队在群里确认口径后再动手，**本文档不对 `master` 做任何改动**。
- 另外，`3db4ce7` 里包含 `backend/lvqing_service/`（吕庆名下目录）和根目录 `sql/`，请相关同学确认归属与位置是否符合 `TEAM_DEV_GUIDE.md` 的目录约定。

## 七、速查

```bash
git branch -a                      # 查看本地与远端分支
git fetch origin --prune           # 同步远端并清理已删除的分支引用
git log --oneline --graph --all    # 查看分支关系
```
