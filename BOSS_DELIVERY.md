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

3. 首次使用点击 **打开 BOSS 职位页**，默认搜索全国的「嵌入式」岗位（城市代码 100010000），在窗口内登录 BOSS；登录 Cookie 保存在：

   ```text
   %APPDATA%\C29999\Codex Console\boss-delivery
   ```

4. 需要模型复核时，点击 **投递设置**，填写 OpenAI 兼容接口地址、模型和 API Key。默认沿用之前使用的：

   ```text
   https://wetoken.shop/v1/chat/completions
   gpt-6.2-astra
   ```

   API Key 只写入 Windows 本机 `QSettings`（`HKCU\Software\GitHubDesk\BossDelivery`），不会进入网页 `localStorage`，日志中会替换成 `***`。

5. 在职位列表页点击 **开始投递**，或在网页助手面板中点 **开始**。每次都可以输入本轮目标（1–50），确认后才启动。取消会保留上轮结果。可在 **投递设置** 调整默认投递目标。
6. 只有确认成功的沟通才计入目标。遇到已沟通、已投递或同批重复编号的岗位，立即点击网页筛选栏的 **清空** 换批。普通筛选未通过的岗位仍逐条跳过。列表用完后先检查自动追加的岗位，再刷新。若按钮不存在，助手继续检查尚未处理的岗位。
   - 「清空」可能重置网页筛选。助手会重新选择 **全国**，核对城市标签和网址后再继续，无法确认时停止。这个选择只影响职位搜索，不改电脑的网络 IP。
   - 换批保留本轮目标和累计进度。已处理过的岗位编号会从刷新后的列表中过滤，避免同一条置顶岗位触发循环。达到目标、没有新岗位或点击停止时结束。
7. 投递结束或停止后，点 **清空** 可以清除桌面及网页助手中的结果、日志和计数。已沟通记录仍会保留，防止重复发送。

## 当前行为

### 筛选规则

- 只看岗位方向和薪资。
- 方向：嵌入式软件、硬件、联调、测试和技术支持均可。标题或职责明确出现嵌入式、embedded、MCU、STM32、固件、主控板等依据时，薪资达标即可直接通过。纯销售和无关岗位跳过。
- API Key 可选。只有薪资达标且存在电子、电路、PCB 等线索但方向仍不明确时，才调用模型复核。未配置 Key 时跳过这类待复核岗位。
- 薪资：日薪下限 ≥ 200 元，或月薪下限 ≥ 4000 元；区间取下限，等于门槛通过。`4–8K` 按月薪 4000–8000 元理解。
- 忽略企业规模、学历、毕业届别、经验、城市、实习/全职身份。
- `面议`、只给上限、无单位或读不到金额时跳过，并记录「无法确认薪资下限」。

### 薪资与同名岗位

- `getCardSalary(card)` 只读当前正在处理的岗位卡片，不读详情区或相邻卡片。通过网页字体的数字映射还原 U+E031 至 U+E03A，保留日薪单位和多薪后缀。
- `getCardJobId(card)` 优先用 `data-jobid`，其次详情链接中的 jobId，最后才用标题、公司和薪资兜底。点击详情区按钮前再次核对岗位 ID，无 ID 时要求标题和薪资组合唯一匹配。
- 每个岗位先按 jobId 重新定位 live card，再读标题、薪资和岗位标识，然后打开/关联该岗位详情。
- 相邻同名卡片只要有不同 jobId，就会分别读取自己的薪资；测试页中的 3–6K 和 6–9K 已验证一拒一过。
- 标题已明确「嵌入式」且卡片有薪资时，详情正文为空仍可继续判定。

### 防重复与停止

- 当 BOSS 确认「已向BOSS发送消息」时，助手会记为已沟通并选择「留在此页」。不会点击「继续沟通」。
- 如果发送结果无法确认，或弹窗没有关闭，助手会停止本轮。请先在 BOSS 消息中核对记录，避免重复沟通。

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

### 本地回归

在项目目录执行以下命令。WebEngine 用例只操作本地模拟页，模型请求测试使用本地 HTTP 服务。

~~~powershell
$env:BOSS_WEBENGINE_TESTS="1"
python -m unittest discover -s tests -p "test_boss*.py" -v
~~~

- 覆盖软硬件匹配、薪资门槛、面议、同名不同薪、空正文、模型复核及取消请求。
- 模拟 BOSS 字体数字、标题和薪资共用父元素、右侧详情沟通按钮、切换岗位、连续两轮去重、判定中及通过后停止。
- 真实职位页只读验证薪资与详情关联。未向真实招聘者发起沟通。

### 启动验证

- `python app.py --page boss` 正常启动主窗口并直接打开 **BOSS 投递** 页。
- 真实 `https://www.zhipin.com/web/geek/jobs` 在窗口内打开并跳转到登录页；助手注入成功，页面右下角出现「BOSS 助手」面板。
- 主窗口级冒烟 `python tests/boss_app_smoke.py`：切到 BOSS 页、跑完模拟岗位，结果为「沟通 2 · 跳过 5 · 失败 0」，点击记录为 `1001`、`2002`。
- 截图：`boss-page.png`（真实登录页）、`boss-app-smoke.png`（主窗口内跑完模拟岗位）。

## 已知边界

- BOSS 页面 DOM 会改版；无法关联岗位时不会点击右侧详情按钮。若网站更换数字字体映射，需要重新核实。
- 刷新依赖 BOSS 筛选栏的「清空」。未找到按钮或 8 秒内未等到稳定的新岗位列表时，本轮结束并保留统计。
- 真正的「立即沟通」由 BOSS 页面按钮触发，平台可能自动发送默认招呼语；本工具不额外发送自定义聊天内容。
- 模型接口必须是 OpenAI 兼容的 `/chat/completions` 形态，并能返回 `choices[0].message.content`。
