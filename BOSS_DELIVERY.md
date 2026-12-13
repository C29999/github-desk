# BOSS 投递助手（PyQt 桌面版）

把 `hyglgithub/boss-delivery-assistant` 的 BOSS 直聘投递能力集成进现有 Codex 控制台主窗口。项目使用 **PyQt5 5.15**，因此网页组件使用同版本的 `QWebEngineView` / `QWebEngineProfile`。

## 改动文件

- `app.py`：顶部 NAV 增加 **BOSS 投递**，加入 `QStackedWidget` 页面、`--page boss` 入口、关闭时停止任务。
- `boss_delivery.py`：新增 BOSS 页面、持久化 Profile、QWebChannel 桥、Python 异步模型客户端和日志/设置 UI。
- `boss_rules.py`：新增薪资区间解析、嵌入式方向判断、模型 JSON 解析。
- `assets/boss_agent.js`：注入 BOSS 页面的助手，保留 `getCardSalary` / `processOneJob` 的卡片关联逻辑。
- `assets/boss_filter_prompt.txt`：用户提供的筛选提示词。
- `vendor/boss-quick-apply.user.js`：v2.4.0.1 基线脚本，供对照和后续升级。
- `requirements.txt`：增加 `PyQtWebEngine`。
- `tests/boss_mock.html`、`tests/test_boss_rules.py`、`tests/test_boss_model.py`、`tests/test_boss_delivery.py`、`tests/boss_app_smoke.py`：离线验收。
- `README.md`、`BOSS_DELIVERY.md`：使用说明和验证记录。

项目原本没有可复用的网页组件或脚本面板，因此 BOSS 页使用 PyQt5 对应的 `QWebEngineView`，并自带一个与桌面端状态同步的页内「BOSS 助手」面板。

## 打开投递页

1. 在 `github-desk` 目录运行 `start.bat`，或执行：

   ```powershell
   python -m pip install -r requirements.txt
   python app.py
   ```

2. 在顶部导航点击 **BOSS 投递**；也可以直接启动到该页：

   ```powershell
   python app.py --page boss
   ```

3. 首次使用点击 **打开 BOSS 职位页**，在窗口内登录 BOSS；登录 Cookie 保存在：

   ```text
   %APPDATA%\C29999\Codex Console\boss-delivery
   ```

4. 点击 **投递设置**，填写 OpenAI 兼容接口地址、模型和 API Key。默认沿用之前使用的：

   ```text
   https://wetoken.shop/v1/chat/completions
   gpt-6.2-astra
   ```

   API Key 只写入 Windows 本机 `QSettings`（`HKCU\Software\GitHubDesk\BossDelivery`），不会进入网页 `localStorage`，日志中会替换成 `***`。

5. 在 BOSS 职位列表页确认岗位已加载，点击 **开始投递**。右侧日志区显示岗位名、卡片实际薪资、判定理由和沟通结果；**停止** 会取消进行中的模型请求。

## 当前行为

### 筛选规则

- 只看岗位方向和薪资。
- 方向：标题或职责明确出现「嵌入式」/ `embedded`，或职责明确属于单片机固件、STM32、板级驱动、嵌入式 Linux 等方向。
- 薪资：日薪下限 ≥ 200 元，或月薪下限 ≥ 4000 元；区间取下限，等于门槛通过。`4–8K` 按月薪 4000–8000 元理解。
- 忽略企业规模、学历、毕业届别、经验、城市、实习/全职身份。
- `面议`、只给上限、无单位或读不到金额时跳过，并记录「无法确认薪资下限」。

### 薪资与同名岗位

- `getCardSalary(card)` 只读当前正在处理的岗位卡片，不读详情区或相邻卡片。
- `getCardJobId(card)` 优先用 `data-jobid`，其次详情链接中的 jobId，最后才用标题+公司兜底。
- 每个岗位先按 jobId 重新定位 live card，再读标题、薪资和岗位标识，然后打开/关联该岗位详情。
- 相邻同名卡片只要有不同 jobId，就会分别读取自己的薪资；测试页中的 3–6K 和 6–9K 已验证一拒一过。
- 标题已明确「嵌入式」且卡片有薪资时，详情正文为空仍可继续判定。

### 防重复与停止

- `QWebEngineScript` 在每次文档加载时注入助手；脚本内有 `window.__bossDesktopAgent` 单例守卫，重复注入只保留一个面板。
- SPA `pushState` / `replaceState` / `popstate` 和 URL 变化会触发路由检查；切页时自动停止当前任务并重建面板。
- Python 端和 JS 端都检查运行令牌。模型返回后、点击「立即沟通」前会再检查一次；停止后旧响应不会触发沟通。
- 页内右下角「BOSS 助手」面板与桌面端按钮共用一个任务，不会启动第二个。

### 与 Tampermonkey 接口的差异

| 原脚本接口 | 桌面版处理 |
| --- | --- |
| `GM_xmlhttpRequest` | 改为 `QWebChannel` → Python `QNetworkAccessManager` 异步 POST；API Key 由 Python 注入 |
| `GM_setValue` / `GM_getValue` | 原脚本头声明了授权，但实际配置读写走 `localStorage`；桌面版把 Key 移到 `QSettings` |
| `unsafeWindow` | 仅原脚本聊天页自动轮询使用；桌面版只保留职位列表投递流程 |
| 页内设置/提示词 | 复用「投递设置」对话框；提示词来自 `assets/boss_filter_prompt.txt` |
| 聊天页自动跟进、自动发简历 | 未纳入本页；本页只做职位列表筛选与发起沟通 |

基线脚本保存在 `vendor/boss-quick-apply.user.js`（v2.4.0.1）。注入网页的 `assets/boss_agent.js` 是针对桌面环境的精简适配，保留 `getCardSalary` / `processOneJob` 的卡片关联逻辑。

## 验证记录

### 规则层（20 项，全部通过）

```powershell
python -m unittest tests.test_boss_rules -v
```

覆盖：4–8K 下限 4000 通过、150–250 元/天因 150 跳过、3–6K 跳过、6–9K 通过、面议原因、只给上限、日均/月薪/年薪单位、方向命中与销售/测试排除、空正文但有标题和薪资仍可判定、模型 JSON 解析失败关闭。

### Python 异步模型请求（2 项，全部通过）

```powershell
python -m unittest tests.test_boss_model -v
```

用本地 mock HTTP 服务验证：

- 真实 `QNetworkAccessManager` POST 异步返回，Authorization 为 `Bearer <key>`；
- 提示词包含 `职位卡片薪资：4-8K`；
- `abort()` 后延迟响应不会调用回调。

### WebEngine 集成验收（5 项，全部通过）

```powershell
$env:BOSS_WEBENGINE_TESTS="1"
$env:QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox"
python -m unittest tests.test_boss_delivery -v
```

使用 `tests/boss_mock.html`，点击只增加 `window.__clicks`，不会联系真实招聘者。验证：

- 「嵌入式软件工程师，4–8K」通过并记录「已发起沟通」；
- 「嵌入式实习生，150–250 元/天」跳过；
- 两张同名「嵌入式开发工程师」3–6K / 6–9K 分别读取薪资，一拒一过；
- 「嵌入式开发，薪资面议」记录「无法确认薪资下限」；
- 已显示「继续沟通」的岗位跳过；
- 模型判定期间点击停止，延迟返回「通过」也不会点击沟通；
- 重复点击开始被忽略，面板始终只有 1 个；
- 刷新网页后仍只有一个面板，助手重新连接；
- 标题写明嵌入式、卡片有薪资、详情正文为空时仍能通过；
- 日志不出现 API Key。

### 启动验证

- `python app.py --page boss` 正常启动主窗口并直接打开 **BOSS 投递** 页。
- 真实 `https://www.zhipin.com/web/geek/jobs` 在窗口内打开并跳转到登录页；助手注入成功，页面右下角出现「BOSS 助手」面板。
- 主窗口级冒烟 `python tests/boss_app_smoke.py`：切到 BOSS 页、跑完模拟岗位，结果为「沟通 2 · 跳过 5 · 失败 0」，点击记录为 `1001`、`2002`。
- 截图：`boss-page.png`（真实登录页）、`boss-app-smoke.png`（主窗口内跑完模拟岗位）。

### 原有功能回归

```powershell
$env:QT_QPA_PLATFORM="offscreen"
python -m unittest discover -s tests -v
```

70 项运行、5 项跳过（跳过的就是需要显式开启的 WebEngine 用例），其余全部通过。

## 已知边界

- BOSS 页面 DOM 会改版；详情区定位采用「已知 class → 语义标题 → 右侧容器」的启发式，失效时日志会提示没抓到岗位要求，不会盲目点击沟通。
- 页面只处理当前已加载的岗位卡片，不自动翻页；需要更多岗位时先在 BOSS 页面滚动加载。
- 真正的「立即沟通」由 BOSS 页面按钮触发，平台可能自动发送默认招呼语；本工具不额外发送自定义聊天内容。
- 模型接口必须是 OpenAI 兼容的 `/chat/completions` 形态，并能返回 `choices[0].message.content`。
