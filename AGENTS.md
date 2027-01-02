# 池鱼错题 · 工作区约定（给 AI 助手）

> 本文件是给后续 AI 会话看的规则。做任何改动前先读。

## 1. 密钥与安全（最高优先级）

- **绝不**把 API Key 写进任何会被 git 跟踪的文件（`_pcwork/server.py` 等）。
- 密钥只放 `data/pc_ai.json`（已被 `.gitignore` 忽略）或环境变量 `DEEPSEEK_API_KEY`。
- 已装 pre-commit 钩子：提交中出现 `sk-…` 会被拦截。手动检查：`git diff --cached | grep -E "sk-[A-Za-z0-9]{20,}"`。
- `data/` 永远不入库；`_patch_*.py` 已加入 `.gitignore`。
- **不要 git push 含密钥/个人数据的内容**；用户说 GitHub 主要用于打包，不要把这个错题项目连密钥推上去。
- 任何涉及密钥、隐私、花钱的操作，**第一时间主动**告诉用户风险（2026-12-13 曾把 key 写进公开仓库导致被盗用，教训）。

## 2. 设计规则：Apple HIG（以后所有界面按这个来）

Apple Human Interface Guidelines 语料已从 GitHub 下载到本地：
`_design_rules/apple-hig/`（51 个文件，来源：`Prisma-Labs-Dev/apple-skills` 的 `skills/hig`）

**本项目所有界面（PC 工作台、手机页、错题卡、弹窗）都按 HIG 原则做：**

| 原则 | 具体要求 |
|---|---|
| 清晰 Clarity | 文字清楚、图标含义明确、留白足够；一个屏幕只突出一件事 |
| 一致性 Consistency | 同一操作在同一位置；字号/颜色/间距/圆角统一；沿用现有组件 |
| 反馈 Feedback | 每个操作有即时反馈：hover / active / loading / toast / 成功失败提示 |
| 可触达 Accessibility | 点击区 ≥ 44×44 px；正文对比度 ≥ 4.5:1；**不靠颜色单独传递信息**（形状+文字，黑白打印可用） |
| 布局 Layout | 8px 栅格；主操作唯一且突出；破坏性操作要确认、能撤销 |
| 文字 Typography | 系统字体栈；正文 ≥ 13–14px；层级 ≤ 3 级；数字用等宽更整齐 |
| 动效 Motion | 150–250ms、有目的、不炫技 |
| 状态 States | 空状态 / 加载 / 错误 / 禁用 都要有明确样式；不要用 `alert()` 做主要反馈（可用 toast/内联） |
| 深色界面 | 深色底 + 高对比文字；强调色只用在主操作和关键标记上 |

> HIG 原文是 iOS 规则，用在 Web/桌面时按上面的方式适配（44px 点击区、对比、层级、一致性、反馈）。
> 查原文：`grep -rn "关键词" _design_rules/apple-hig/`；索引见 `apple-hig/hig-index.md`。

## 3. 项目要点

- 入口：`_pcwork/server.py`（端口 8766）、`_pcwork/workbench.py`（排版/渲染）、`_pcwork/ui/index.html`（PC 工作台）、`_pcwork/watchdog.py`
- 数据：`data/errors.jsonl`（错题）、`data/notes.jsonl`、`data/images/`、`data/pages/`（整页快照）、`data/pages.jsonl`（页面存档/打印日志）
- 页面制打印：**一页 = A4 一面**；页号按学科 `A01…`（数学 A、语文 B、英语 C、物理 D、化学 E、生物 F、政治 G、历史 H、地理 I）；每页只放一个学科
- 接口：`/api/page/current`、`/api/page/add`、`/api/page/remove`、`/api/page/print`、`/api/page/reprint`、`/api/page/copy`、`/api/pages`、`/page/<code>`；手机 `/m`（查看/搜索）、`/phone`（拍照）、`/mb`（手机排版：加题/移除/上下移/预览/触发电脑打印/存档）
- 测试：用 `_run_safe.py` 跑（会备份/还原真实数据），别直接跑会改真实数据的脚本；**不要向真实打印机发测试任务**（用 `__test__` 假打印机）
- 图片/OCR：`data/pc_ai.json` 里的 key；服务重启：`pythonw.exe _pcwork\watchdog.py`
- AI 识别（`_ai_ocr`）：一次返回**题干文字 + 重绘示意图**；重绘图存在该题的 `figs: [{title, svg}]`（`errors.jsonl`），前端可预览/单张删除。打印默认用「文字题干 + 重绘图」、**不印原照片**；勾选「印原照片」（`show_photo: true`）或在没有文字且没有重绘图时才印原照片。
- 字段照片与留白：错因/我的理解/答案栏可以**只挂照片不写字**（会印出栏目标题+照片），字段照片计入卡片高度、随每页题数缩放；「排版细节 → 草稿留白」填 mm 会在卡片末尾留白（完整版/精简版也生效）。字段里加回车也能顶出空白，但空格无效、纯空行字段会被跳过。
- 手机相机：手机 App 不能直接调系统相机（Flet 0.28.3 没有相机控件；官方 flet-camera 需 Flet ≥ 0.81）。要直拍用电脑工作台「拍照导入」里的二维码 → 手机浏览器 `/phone` → `capture=environment` 直调系统相机，上传带 `auto=1`，拍完直接进错题本并后台 AI 转写+重绘，**不经过待归类列表**。


## 3.5 推送后不要等打包（省 token）

- `git push` 后**直接结束回复**，不要轮询 GitHub Actions / 等 Release 完成——用户那边会自己看到打包结果。
- 告诉用户「已推送，会自动打包」即可。

## 4. 智能体直接操作错题本（用户授权）

用户希望不用一个个点：说一句（例："把数学-001~004 排成一页 A05 并打印"），我直接调接口完成。

PC 工作台 HTTP API：`http://127.0.0.1:8766`
- `GET /api/state` → `errors[]`（`id` 形如 `eid:<event_id>`、`code` 科学-001、`title/subject/mistake/idea/answer/page_code/printed`）
- `GET /api/pages` → 电子错题本页列表（`code, subject, count, printed, last_printed, ids`）
- `GET /api/page/current` → 当前草稿页
- `POST /api/page/add {"id":"eid:..."}` → 加入当前页（超一页会 400 提示"放满了"）
- `POST /api/page/remove {"id":...}` / `POST /api/page/clear {}`
- `POST /api/page/print {"dry":true}` → **只保存到电子错题本（不打印）**；带 `printer` → 打印并存档
- `POST /api/page/reprint {"code":"A01"}` → 打印电子错题本里的某一页（打印次数 +1）
- `POST /api/page/copy {"code":"A01"}` → 复制为新草稿页
- `GET /page/A01` → 该页快照 HTML

PowerShell 例子：
```powershell
$b = @{id='eid:xxx'} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8766/api/page/add -ContentType 'application/json' -Body $b
```
可用 `_pcwork/agent_ops.py` 做批量：`pool`（看错题池）/ `pages`（看电子错题本）/ `new 数学-001 数学-002`（清草稿并从池里取题）/ `add 数学-003` / `save`（只保存不打印）/ `print`（保存并打印当前草稿）/ `print-page A01`（打印电子错题本的某页）。

> 2026-12-26 起：手机端（池鱼Study）**已删除**「错题卡排版」页——手机只管上传/搜索/AI 分类；排版、电子错题本、打印都在 PC 工作台（本页 §3 里提到的 /mb 手机网页版是旧实验，手机 App 里没有排版）。
