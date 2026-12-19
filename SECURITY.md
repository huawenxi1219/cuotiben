# 安全约定（密钥不上传）

本仓库为公开仓库（手机直接下载和免费云端打包需要）。真实密钥只放在本机，绝不写进源码、补丁脚本、测试、截图、文档、提交信息或 Issue。

## 密钥放在哪里

- 工作台 `_pcwork/server.py`：优先读环境变量 `DEEPSEEK_API_KEY`；也可以放本机 `data/pc_ai.json`（`data/` 已被 `.gitignore` 忽略）。源码里的默认值永远是空。
- 桌面端 `main.py`：密钥只保存在本机 `data/ai_config.json`，该目录同样不提交。
- 不要把 `.env`、`.keystore`、`.jks`、`.p12`、`.pem`、`.key`、`keystore_base64.txt`、`ai_config.json`、`pc_ai.json` 加入 Git。
- 不在截图、录屏、聊天记录或日志里展示完整密钥。怀疑泄露时先到服务商控制台**吊销**，再清理文件和历史；清理历史不能代替吊销。

## 三道自动检查

1. **提交前** `.githooks/pre-commit`：扫描暂存区里所有文件的密钥格式和危险文件名，发现问题就阻止提交，只打印规则和文件名，不打印密钥本身。
2. **推送前** `.githooks/pre-push`：扫描所有可达提交、标签、文件内容和提交说明，发现问题就阻止推送。
3. **GitHub Actions** `.github/workflows/secret-guard.yml`：每次 push/PR 在云端再扫一遍完整历史，防止本地用 `--no-verify` 绕过。

本机仓库已设置 `git config core.hooksPath .githooks`。如果在另一台电脑克隆，请在该仓库根目录执行一次：

```bash
git config core.hooksPath .githooks
```

也可以手动检查：

```bash
python tools/secret_guard.py --staged
python tools/secret_guard.py --history
```

检查通过会输出 `OK (0 findings)`。如果报警，先撤销该提交或移除密钥；确认是误报也要人工看过后再处理，不要习惯性使用 `--no-verify`。本地钩子可能被绕过，所以 GitHub 仓库也同时开启了（公开仓库免费的）Secret scanning 和 Push protection。

## 2026-12-19 清理记录

- 已吊销并移除原先硬编码的 DeepSeek 密钥；另一个旧智谱免费密钥和两份 Android 签名密钥库也一起从可达历史清除。
- 已重写本仓库全部可达引用（分支和标签），同时移除了历史中的 `data/` 个人数据。
- GitHub 可能仍缓存清理前的不可达旧对象。**旧密钥必须保持吊销，不能用“清过历史”代替吊销。** 如需彻底清除旧缓存，联系 GitHub Support 或重建新仓库。
- 清理备份只保存在本机 `%LOCALAPPDATA%` 的受保护目录，不在仓库里，也不要上传。
