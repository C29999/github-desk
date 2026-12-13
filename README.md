# GitHub Desk

GitHub Desk 是一款用 Python 和 PyQt5 编写的中文桌面工具，可以浏览 Git 提交分支图、管理 GitHub 仓库和处理 Issues。

安装下方依赖后，双击 `start.bat` 或运行 `python app.py` 可打开集成 Codex 会话管理的控制台。「会话监控」左侧只列出过去 72 小时有活动的对话，可按最后使用时间、上下文占用率和累计 Token 用量降序排列，点击会话即在右侧查看指标、速率走势和请求明细。上下文占用率取最近一次输入 Token 数除以模型窗口，累计用量覆盖整段会话。模型统计、技能库和 GitHub 仓库也可从顶部导航进入。

顶部导航还包含 **BOSS 投递**：用持久化 `QWebEngineProfile` 在窗口内登录 BOSS，只按「嵌入式方向 + 薪资下限」筛选岗位，模型请求由桌面端 Python 异步发出。首次使用在「投递设置」填写 API Key；规则、Tampermonkey 接口差异和验收记录见 [BOSS_DELIVERY.md](BOSS_DELIVERY.md)。

## 在 Windows 上运行

安装 Git 和 Python 后，在 PowerShell 中运行以下命令。项目已在 Python 3.13 上测试。

```powershell
git clone https://github.com/C29999/github-desk.git
cd github-desk
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\run_github_manager.bat
```

之后可以双击 `run_github_manager.bat` 启动。在“连接设置”中输入自己的 GitHub Personal Access Token。

## 提交分支图

- 左侧选择仓库，默认打开提交分支图。
- 顶部可切换全部分支或单个分支。分支标签位于当前分支的头提交处。
- 彩色线路对应真实的 Git 父子关系，实心圆表示普通提交，空心圆表示合并提交。没有分叉的历史会显示为一条线。
- 单击提交查看完整说明、作者、SHA 和父提交；点击父提交可以跳转，双击提交在 GitHub 打开。
- 支持方向键、Home / End 选择提交，回车在 GitHub 打开。
- 查找框在已经加载的记录中查找说明、作者、SHA 或分支名，回车前往下一处匹配。查找不会隐藏其他提交，以保持线路完整。
- 每次按各分支读取最多 50 次提交，重复的共同祖先会合并。点击“加载更早提交”继续读取。虚线表示父提交还未加载。
- 时间使用 UTC+8，来自 Git 的 committer 时间（缺失时使用 author 时间），不是推送到 GitHub 的时间。排序优先保证子提交在父提交上方，即使提交者的时钟不同也不会画反线路。
- 分页固定在首次读取的分支头 SHA；点击“刷新历史”获取最新分支和提交。

## 仓库和 Issues

保留新建、编辑、删除仓库，以及查看、新建、关闭 Issues 的操作。仓库列表读取所有分页；Issues 页当前显示首批最多 100 条 API 记录，列表中排除 Pull Requests。

选择仓库后，点击右上角“可见性：公开 / 私有”，或者“仓库操作 → 切换公开 / 私有”。工具先读取最新状态，在弹窗中显示完整仓库名、当前状态和切换影响；选择另一种可见性并确认后才会提交。成功后，顶部按钮、仓库标签和侧栏同步更新。

切换需要仓库管理员权限，fine-grained Token 还需要该仓库的 `Administration: Read and write` 权限。组织策略或 Fork 限制可能阻止切换；失败时会显示 GitHub 的错误及检查提示。编辑仓库描述不会顺带修改可见性。

写入不自动重试。遇到网络超时会读取实际状态核对；仍无法确认时，先刷新仓库列表再操作，避免按过期状态重复切换。

工具优先读取同目录的 `github_token.txt`，其次读取现有的 `~/.workbuddy/mcp.json` GitHub Authorization 配置。也可通过“连接设置”输入 Token，仅用于本次运行。不要将凭据文件提交到版本库。

关闭窗口时会等待正在执行的请求退出；切换仓库或账户会丢弃旧请求的结果。只读请求遇到临时网络连接失败或 HTTP 502 / 503 / 504 时最多重试一次，写入操作不自动重试。

## 验证

运行 `python -m unittest discover -s tests -v`。测试覆盖分叉、合并、多个父提交、分页、时钟偏差、未加载父节点、筛选与异步切换。测试使用独立的数据，不会写入 GitHub。

## 许可证

本项目采用 [GNU General Public License v3.0](LICENSE)。
