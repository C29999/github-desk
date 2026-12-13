/* BOSS 投递助手 · PyQt 桌面适配版
 *
 * 基线：boss-quick-apply.user.js v2.4.0.1（保留 getCardSalary / processOneJob
 * 的卡片关联思路）。桌面版把 GM_xmlhttpRequest 换成 QWebChannel → Python
 * QNetworkAccessManager，API Key 不进入网页。
 */
(function () {
  "use strict";

  var VERSION = "1.0.0-desktop";
  if (window.__bossDesktopAgent && window.__bossDesktopAgent.version === VERSION) {
    try {
      window.__bossDesktopAgent.ping();
    } catch (e) {}
    return;
  }
  if (window.__bossDesktopAgent) {
    try {
      window.__bossDesktopAgent.dispose();
    } catch (e) {}
  }

  var CONTACTED_KEY = "bossDesktopContacted";
  var PANEL_ID = "boss-desktop-panel";
  var STYLE_ID = "boss-desktop-style";
  var state = {
    running: false,
    runId: 0,
    requestSeq: 0,
    bridge: null,
    testBridge: null,
    bridgeReady: false,
    pending: new Map(),
    stats: { greeted: 0, skipped: 0, failed: 0 },
    results: [],
    logs: [],
    panelOpen: false,
    disposed: false,
    config: Object.assign(
      {
        maxJobs: 10,
        interval: 2500,
        minDaily: 200,
        minMonthly: 4000,
        hasKey: false,
        model: "",
        apiUrl: "",
        testMode: false
      },
      window.__BOSS_DESKTOP_CONFIG__ || {}
    )
  };
  var els = {};
  var watchdog = null;

  function text(value, max) {
    var out = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
    var limit = max || 220;
    return out.length > limit ? out.slice(0, limit) + "…" : out;
  }

  function delay(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, Math.max(0, Number(ms) || 0));
    });
  }

  function isAlive(runId) {
    return state.running && state.runId === runId;
  }

  function pageKey() {
    var path = location.pathname || "";
    if (path.indexOf("/chat") !== -1) return "chat";
    if (path.indexOf("/notify-set") !== -1) return "greet-set";
    if (
      /\/web\/geek\/jobs?(\/|$)/.test(path) ||
      path.indexOf("/web/geek/recommend") !== -1 ||
      path.indexOf("/web/geek/job-list") !== -1 ||
      path.indexOf("/job_detail/") !== -1
    ) {
      return "job-list";
    }
    return "other";
  }

  function isBossPage() {
    if (state.config.testMode) return true;
    if (location.protocol === "file:") return true;
    return /(^|\.)zhipin\.com$/i.test(location.hostname || "");
  }

  function isJobListPage() {
    if (state.config.testMode) return true;
    return pageKey() === "job-list";
  }

  // ---------------- 日志 / 结果 / 状态 ----------------

  function log(message) {
    var line = text(message, 500);
    state.logs.push(line);
    if (state.logs.length > 200) state.logs.shift();
    try {
      console.log("[BOSS桌面助手]", line);
    } catch (e) {}
    renderPanelLog();
    if (state.bridge) {
      try {
        state.bridge.log(line);
      } catch (e) {}
    } else if (state.testBridge && state.testBridge.log) {
      try {
        state.testBridge.log(line);
      } catch (e) {}
    }
  }

  function notifyState(message) {
    setPanelStatus(message || (state.running ? "投递中" : "未运行"));
    if (state.bridge) {
      try {
        state.bridge.stateChanged(
          JSON.stringify({
            running: state.running,
            runId: state.runId,
            stats: state.stats,
            message: message || "",
            url: location.href
          })
        );
      } catch (e) {}
    }
  }

  function addResult(row) {
    var clean = {
      title: text(row.title, 120),
      salary: text(row.salary || "未读到", 80),
      decision: text(row.decision, 20),
      reason: text(row.reason, 220),
      result: text(row.result, 80),
      jobId: text(row.jobId, 160)
    };
    state.results.push(clean);
    if (state.results.length > 300) state.results.shift();
    if (state.bridge) {
      try {
        state.bridge.jobResult(JSON.stringify(clean));
      } catch (e) {}
    }
    return clean;
  }

  function updateStats() {
    notifyState();
  }

  // ---------------- 桌面桥接 ----------------

  function connectBridge(attempt) {
    if (state.disposed || state.bridge || state.testBridge) return;
    attempt = attempt || 0;
    if (window.__BOSS_TEST_BRIDGE__) {
      state.testBridge = window.__BOSS_TEST_BRIDGE__;
      state.bridgeReady = true;
      log("测试桥接已连接");
      setPanelStatus("就绪");
      return;
    }
    if (
      typeof QWebChannel === "undefined" ||
      typeof qt === "undefined" ||
      !qt ||
      !qt.webChannelTransport
    ) {
      if (attempt < 40) setTimeout(function () { connectBridge(attempt + 1); }, 250);
      else log("桌面桥接未连接：模型判定将不可用");
      return;
    }
    try {
      new QWebChannel(qt.webChannelTransport, function (channel) {
        var boss = channel && channel.objects && channel.objects.boss;
        if (!boss) {
          if (attempt < 40) setTimeout(function () { connectBridge(attempt + 1); }, 250);
          return;
        }
        state.bridge = boss;
        state.bridgeReady = true;
        if (boss.verdictReady && boss.verdictReady.connect) {
          boss.verdictReady.connect(onVerdict);
        }
        log("桌面桥接已连接");
        setPanelStatus("就绪");
      });
    } catch (e) {
      if (attempt < 40) setTimeout(function () { connectBridge(attempt + 1); }, 500);
      else log("桌面桥接初始化失败：" + e.message);
    }
  }

  function onVerdict(requestId, runId, verdictJson) {
    var item = state.pending.get(String(requestId));
    if (!item) return;
    state.pending.delete(String(requestId));
    clearTimeout(item.timer);
    try {
      item.resolve(JSON.parse(verdictJson));
    } catch (e) {
      item.resolve({ match: false, reason: "判定结果无法解析" });
    }
  }

  function requestJudge(payload) {
    if (state.testBridge && typeof state.testBridge.judge === "function") {
      return Promise.resolve(state.testBridge.judge(payload)).catch(function (e) {
        return { match: false, reason: "测试判定失败：" + e.message };
      });
    }
    if (!state.bridge) {
      return Promise.resolve({ match: false, reason: "桌面桥接未连接，未调用模型" });
    }
    var requestId = "req-" + ++state.requestSeq;
    return new Promise(function (resolve) {
      var timer = setTimeout(function () {
        if (state.pending.has(requestId)) {
          state.pending.delete(requestId);
          resolve({ match: false, reason: "模型判定超时" });
        }
      }, 45000);
      state.pending.set(requestId, { resolve: resolve, timer: timer });
      try {
        state.bridge.requestJudge(
          requestId,
          String(state.runId),
          JSON.stringify(payload)
        );
      } catch (e) {
        state.pending.delete(requestId);
        clearTimeout(timer);
        resolve({ match: false, reason: "桌面桥接调用失败：" + e.message });
      }
    });
  }

  function cancelPending(reason) {
    state.pending.forEach(function (item) {
      clearTimeout(item.timer);
      item.resolve({ match: false, cancelled: true, reason: reason || "已停止" });
    });
    state.pending.clear();
  }

  // ---------------- 面板 ----------------

  function ensurePanel() {
    if (!isBossPage() || state.disposed) return;
    var old = document.getElementById(PANEL_ID);
    if (old) old.remove();
    if (!document.body) return;

    var style = document.getElementById(STYLE_ID);
    if (!style) {
      style = document.createElement("style");
      style.id = STYLE_ID;
      style.textContent =
        "#" + PANEL_ID + "{position:fixed;right:16px;bottom:16px;z-index:2147483647;font-family:'Microsoft YaHei UI','Segoe UI',sans-serif;font-size:12px;color:#22344f}" +
        "#" + PANEL_ID + " .bd-toggle{display:flex;align-items:center;gap:7px;border:1px solid #cfe0ff;background:#fff;color:#1a56b0;border-radius:20px;padding:8px 13px;box-shadow:0 8px 24px rgba(31,74,145,.18);cursor:pointer;font-weight:600}" +
        "#" + PANEL_ID + " .bd-dot{width:8px;height:8px;border-radius:50%;background:#9aa8bd;display:inline-block}" +
        "#" + PANEL_ID + ".running .bd-dot{background:#1f9d74;box-shadow:0 0 0 3px rgba(31,157,116,.16)}" +
        "#" + PANEL_ID + " .bd-body{display:none;width:320px;margin-top:8px;background:#fff;border:1px solid #dbe6f7;border-radius:12px;box-shadow:0 14px 40px rgba(22,49,96,.2);overflow:hidden}" +
        "#" + PANEL_ID + ".open .bd-body{display:block}" +
        "#" + PANEL_ID + " .bd-status{padding:10px 12px 6px;color:#5d7191;font-size:12px}" +
        "#" + PANEL_ID + " .bd-actions{display:flex;gap:8px;padding:0 12px 10px}" +
        "#" + PANEL_ID + " .bd-actions button{border:1px solid #d7e3f6;background:#f7faff;color:#315587;border-radius:7px;padding:6px 12px;cursor:pointer;font-size:12px}" +
        "#" + PANEL_ID + " .bd-actions button.primary{background:#3974ed;border-color:#3974ed;color:#fff}" +
        "#" + PANEL_ID + " .bd-actions button:disabled{opacity:.45;cursor:default}" +
        "#" + PANEL_ID + " .bd-log{max-height:150px;overflow:auto;background:#f8fafd;border-top:1px solid #edf2f9;padding:9px 12px;white-space:pre-wrap;line-height:1.55;color:#536987;font-size:11px}" +
        "#" + PANEL_ID + " .bd-hint{padding:7px 12px 9px;color:#8b9ab0;font-size:10px}";
      (document.head || document.documentElement).appendChild(style);
    }

    var panel = document.createElement("div");
    panel.id = PANEL_ID;
    var toggle = document.createElement("button");
    toggle.className = "bd-toggle";
    toggle.type = "button";
    var dot = document.createElement("span");
    dot.className = "bd-dot";
    var label = document.createElement("span");
    label.textContent = "BOSS 助手";
    toggle.appendChild(dot);
    toggle.appendChild(label);
    toggle.addEventListener("click", function () {
      state.panelOpen = !state.panelOpen;
      panel.classList.toggle("open", state.panelOpen);
    });

    var body = document.createElement("div");
    body.className = "bd-body";
    var status = document.createElement("div");
    status.className = "bd-status";
    status.textContent = state.running ? "投递中…" : "未运行";
    var actions = document.createElement("div");
    actions.className = "bd-actions";
    var startBtn = document.createElement("button");
    startBtn.className = "primary";
    startBtn.textContent = "开始";
    startBtn.addEventListener("click", function () {
      if (state.bridge) state.bridge.requestStart();
      else start();
    });
    var stopBtn = document.createElement("button");
    stopBtn.textContent = "停止";
    stopBtn.addEventListener("click", function () {
      if (state.bridge) state.bridge.requestStop();
      else stop("页面面板停止");
    });
    actions.appendChild(startBtn);
    actions.appendChild(stopBtn);
    var logBox = document.createElement("div");
    logBox.className = "bd-log";
    var hint = document.createElement("div");
    hint.className = "bd-hint";
    hint.textContent = "与桌面端共用同一个任务；重复点击不会启动第二个实例。";
    body.appendChild(status);
    body.appendChild(actions);
    body.appendChild(logBox);
    body.appendChild(hint);
    panel.appendChild(toggle);
    panel.appendChild(body);
    document.body.appendChild(panel);

    els.panel = panel;
    els.status = status;
    els.startBtn = startBtn;
    els.stopBtn = stopBtn;
    els.logBox = logBox;
    setPanelStatus(state.running ? "投递中" : "未运行");
    renderPanelLog();
  }

  function removePanel() {
    var panel = document.getElementById(PANEL_ID);
    if (panel) panel.remove();
    els = {};
  }

  function setPanelStatus(message) {
    if (!els.panel) return;
    els.panel.classList.toggle("running", !!state.running);
    if (els.status) els.status.textContent = message || (state.running ? "投递中…" : "未运行");
    if (els.startBtn) els.startBtn.disabled = !!state.running;
    if (els.stopBtn) els.stopBtn.disabled = !state.running;
  }

  function renderPanelLog() {
    if (!els.logBox) return;
    els.logBox.textContent = state.logs.slice(-8).join("\n");
    els.logBox.scrollTop = els.logBox.scrollHeight;
  }

  // ---------------- 岗位卡片 ----------------

  function getJobCards() {
    var cards = Array.prototype.slice.call(document.querySelectorAll("li.job-card-box"));
    if (!cards.length) {
      cards = Array.prototype.slice.call(
        document.querySelectorAll(".job-list-box .job-card-wrapper, ul.job-list-box > li")
      );
    }
    return cards.filter(Boolean);
  }

  function cardTitle(card) {
    if (!card) return "未知职位";
    var el = card.querySelector(".job-name, .job-title, [class*='job-name']");
    if (el && el.textContent.trim()) return el.textContent.trim();
    return text(card.getAttribute("data-title") || "未知职位", 120);
  }

  /** 只读当前这张卡片的薪资，避免读到相邻卡片或尚未切换的详情区。 */
  function getCardSalary(card) {
    if (!card) return "";
    var field = card.querySelector(
      ".job-salary, .salary, .salary-text, [class*='salary'], [class*='Salary']"
    );
    if (field) {
      var direct = text(field.textContent, 80);
      if (direct) return direct;
    }
    var lines = String(card.innerText || "")
      .split(/\r?\n/)
      .map(function (line) { return line.trim(); })
      .filter(Boolean);
    var pattern = /(?:面议|最高\s*\d|\d+(?:\.\d+)?\s*[-~～至–—]\s*\d+(?:\.\d+)?\s*[kK千]|\d+\s*元?\s*[/／]\s*(?:天|日|月|时|小时))/;
    for (var i = 0; i < lines.length; i++) {
      if (lines[i].length <= 40 && pattern.test(lines[i])) return lines[i];
    }
    return "";
  }

  function getCardJobId(card) {
    if (!card) return "";
    try {
      if (card.dataset) {
        var datasetId = card.dataset.jobid || card.dataset.lid || card.dataset.jobId;
        if (datasetId) return String(datasetId);
        if (card.dataset.bossDesktopId) return String(card.dataset.bossDesktopId);
      }
      var a = card.querySelector('a[href*="/job_detail/"]');
      if (!a && card.tagName === "A") a = card;
      if (a) {
        var href = a.getAttribute("href") || "";
        var match = href.match(/job_detail\/([^.\/?#]+)\.html/);
        if (match) return match[1];
      }
      var inner = card.querySelector("[data-jobid]");
      if (inner && inner.dataset && inner.dataset.jobid) return inner.dataset.jobid;
      var title = cardTitle(card);
      var company = card.querySelector(".company-name, .company-info .name");
      if (title) {
        return (title + "|" + (company ? company.textContent.trim() : "")).slice(0, 120);
      }
    } catch (e) {}
    return "";
  }

  function ensureCardId(card, index) {
    var id = getCardJobId(card);
    if (id) return id;
    var fallback =
      "card-" + index + "-" + (cardTitle(card) + "|" + getCardSalary(card)).slice(0, 80);
    try {
      card.dataset.bossDesktopId = fallback;
    } catch (e) {}
    return fallback;
  }

  function findCardById(jobId) {
    if (!jobId) return null;
    var cards = getJobCards();
    for (var i = 0; i < cards.length; i++) {
      if (getCardJobId(cards[i]) === jobId) return cards[i];
    }
    return null;
  }

  function normalizeBtnText(value) {
    return String(value || "").replace(/\s+/g, "").trim();
  }

  function isAlreadyGreeted(value) {
    var t = normalizeBtnText(value);
    return (
      t.indexOf("继续沟通") !== -1 ||
      t.indexOf("继续聊") !== -1 ||
      t.indexOf("已沟通") !== -1 ||
      t.indexOf("已投递") !== -1
    );
  }

  function isGreetButton(value) {
    var t = normalizeBtnText(value);
    return t.indexOf("立即沟通") !== -1 || t === "沟通" || t.indexOf("打招呼") !== -1;
  }

  function getCardChatButton(card) {
    if (!card) return null;
    var selectors = [
      ".job-card-footer a.op-btn-chat",
      "a.op-btn-chat",
      ".op-btn-chat",
      ".btn-startchat",
      ".job-card-footer .btn",
      ".start-chat-btn"
    ];
    for (var i = 0; i < selectors.length; i++) {
      var el = card.querySelector(selectors[i]);
      if (el) return el;
    }
    return null;
  }

  function isCardAlreadyGreeted(card) {
    var btn = getCardChatButton(card);
    return !!(btn && isAlreadyGreeted(btn.textContent));
  }

  // ---------------- 详情区 ----------------

  var DETAIL_SCOPES = [
    ".job-detail-op",
    ".job-detail-box",
    ".job-detail-section",
    ".job-detail-container",
    ".detail-content",
    "#job-detail",
    "#detail"
  ];

  function isOwnElement(el) {
    try {
      return !!(el && el.closest && el.closest("#" + PANEL_ID + ", #" + STYLE_ID));
    } catch (e) {
      return false;
    }
  }

  function isJobCardArea(el) {
    try {
      if (!el || !el.closest) return false;
      if (el.closest("li.job-card-box, .job-card-wrapper")) return true;
      return el.querySelectorAll("li.job-card-box, .job-card-wrapper").length > 1;
    } catch (e) {
      return false;
    }
  }

  function looksLikeDetail(el) {
    if (!el) return false;
    if (
      el.querySelector(
        ".job-sec-text, .position-name, [class*='job-desc'], [class*='position-name'], h1"
      )
    ) {
      return true;
    }
    var content = (el.textContent || "").replace(/\s+/g, "");
    return (
      content.length > 60 &&
      /职位描述|岗位职责|任职要求|岗位要求|工作职责|职位详情/.test(content)
    );
  }

  function findDetailRoot() {
    var fallback = null;
    for (var i = 0; i < DETAIL_SCOPES.length; i++) {
      var nodes = document.querySelectorAll(DETAIL_SCOPES[i]);
      for (var j = 0; j < nodes.length; j++) {
        var el = nodes[j];
        if (isOwnElement(el) || isJobCardArea(el)) continue;
        if (looksLikeDetail(el)) return el;
        if (!fallback) {
          try {
            var rect = el.getBoundingClientRect();
            if (rect.height > 180 && (el.textContent || "").trim().length > 80) {
              fallback = el;
            }
          } catch (e) {}
        }
      }
    }
    return fallback;
  }

  function cleanDetail(value) {
    return String(value || "")
      .replace(/[\u200b-\u200d\ufeff]/g, "")
      .replace(/[ \t\u00a0\u3000]+/g, " ")
      .replace(/\s*\n\s*/g, "\n")
      .replace(/\n{2,}/g, "\n")
      .trim()
      .slice(0, 3000);
  }

  function readDetail() {
    var root = findDetailRoot();
    if (!root) return { title: "", description: "", jobId: "", signature: "" };
    var title = "";
    var titleSelectors = [".position-name", ".job-name", "h1", ".job-title"];
    for (var i = 0; i < titleSelectors.length; i++) {
      var titleEl = root.querySelector(titleSelectors[i]);
      if (titleEl && titleEl.textContent.trim()) {
        title = titleEl.textContent.trim();
        break;
      }
    }
    var descEl = root.querySelector(
      ".job-sec-text, .job-detail-section .text, .job-detail-box .text, [class*='job-desc'], .text"
    );
    var description = descEl ? descEl.textContent.trim() : "";
    if (description.length < 20) description = (root.textContent || "").trim();
    description = cleanDetail(description);
    var jobId = "";
    if (root.dataset && root.dataset.jobid) jobId = String(root.dataset.jobid);
    if (!jobId) {
      var inner = root.querySelector("[data-jobid]");
      if (inner && inner.dataset && inner.dataset.jobid) jobId = String(inner.dataset.jobid);
    }
    if (!jobId) {
      var link = root.querySelector('a[href*="job_detail/"]');
      if (link) {
        var match = (link.getAttribute("href") || "").match(/job_detail\/([^.\/?#]+)\.html/);
        if (match) jobId = match[1];
      }
    }
    return {
      title: title,
      description: description,
      jobId: jobId,
      signature: title + "\n" + description.slice(0, 200)
    };
  }

  function sameTitle(a, b) {
    var x = String(a || "").replace(/\s+/g, "");
    var y = String(b || "").replace(/\s+/g, "");
    if (!x || !y) return false;
    return x === y || x.indexOf(y) === 0 || y.indexOf(x) === 0;
  }

  async function waitForDetail(title, prevSignature, jobId, runId) {
    var deadline = Date.now() + 3500;
    while (Date.now() < deadline) {
      if (!isAlive(runId)) return null;
      var detail = readDetail();
      if (detail.jobId && jobId) {
        if (detail.jobId === jobId) return detail;
      } else if (detail.title && sameTitle(detail.title, title)) {
        if (detail.signature !== prevSignature || Date.now() > deadline - 2900) {
          return detail;
        }
      } else if (detail.signature && detail.signature !== prevSignature && !jobId) {
        return detail;
      }
      await delay(120);
    }
    var last = readDetail();
    if (last.jobId && jobId && last.jobId !== jobId) {
      last.stale = true;
      last.description = "";
    }
    return last;
  }

  // ---------------- 交互 ----------------

  function simulateClick(element) {
    if (!element) return;
    try {
      element.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
      element.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }));
      element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    } catch (e) {
      try {
        element.click();
      } catch (e2) {}
    }
  }

  async function waitApplyResult(beforeText, button, timeout) {
    var before = normalizeBtnText(beforeText);
    var deadline = Date.now() + (timeout || 5000);
    while (Date.now() < deadline) {
      if (button && button.isConnected) {
        var now = normalizeBtnText(button.textContent);
        if (now && now !== before) return true;
      }
      var modal = document.querySelector(
        '.greet-boss-dialog, .dialog-container, .dialog-wrap, [class*="greet"][class*="dialog"]'
      );
      if (modal) return true;
      var toast = document.querySelector(".toast, .message-tip, .ui-tip, [class*='toast']");
      if (toast && /成功|已发送|已投递|已沟通|打招呼|发送成功/.test(toast.textContent || "")) {
        return true;
      }
      await delay(150);
    }
    return false;
  }

  function loadContacted() {
    try {
      var raw = localStorage.getItem(CONTACTED_KEY);
      var list = raw ? JSON.parse(raw) : [];
      return new Set(Array.isArray(list) ? list.map(String) : []);
    } catch (e) {
      return new Set();
    }
  }

  function markContacted(jobId) {
    if (!jobId) return;
    var set = loadContacted();
    set.add(String(jobId));
    try {
      localStorage.setItem(
        CONTACTED_KEY,
        JSON.stringify(Array.prototype.slice.call(set).slice(-500))
      );
    } catch (e) {}
  }

  // ---------------- 单个岗位 ----------------

  async function processOneJob(card, index, total, runId) {
    if (!card || !isAlive(runId)) return false;
    var jobId = ensureCardId(card, index);
    var liveCard = findCardById(jobId) || card;
    var title = cardTitle(liveCard);
    var salary = getCardSalary(liveCard);
    var label = "[" + (index + 1) + "/" + total + "] " + title + (salary ? " · " + salary : "");
    log(label + " | 岗位标识 " + jobId + " | 卡片薪资 " + (salary || "未读到"));

    if (isCardAlreadyGreeted(liveCard)) {
      state.stats.skipped++;
      updateStats();
      var skipRow = addResult({
        title: title,
        salary: salary,
        decision: "跳过",
        reason: "已沟通过",
        result: "未沟通",
        jobId: jobId
      });
      log(label + " ❌ 跳过：" + skipRow.reason);
      return false;
    }
    if (loadContacted().has(String(jobId))) {
      state.stats.skipped++;
      updateStats();
      addResult({
        title: title,
        salary: salary,
        decision: "跳过",
        reason: "本地记录已沟通过",
        result: "未沟通",
        jobId: jobId
      });
      log(label + " ❌ 跳过：本地记录已沟通过");
      return false;
    }

    var prevSignature = readDetail().signature;
    try {
      liveCard.scrollIntoView({ behavior: "smooth", block: "center" });
    } catch (e) {}
    await delay(250);
    simulateClick(liveCard);
    var detail = await waitForDetail(title, prevSignature, jobId, runId);
    await delay(200);
    if (!isAlive(runId)) {
      log(label + " 已停止，未发起判定。");
      return false;
    }
    if (detail && detail.jobId) {
      log(
        label +
          " 详情关联：" +
          detail.jobId +
          (detail.stale ? "（未切到本岗位，正文已丢弃）" : "")
      );
    } else if (detail && detail.title) {
      log(label + " 详情关联：标题匹配（页面未提供 jobId）");
    } else {
      log(label + " 未读到详情正文，按卡片标题与薪资判断");
    }

    var description = detail && !detail.stale ? detail.description : "";
    var hasCardFacts = Boolean(title && salary);
    if ((!description || description.length < 20) && !hasCardFacts) {
      state.stats.failed++;
      updateStats();
      addResult({
        title: title,
        salary: salary,
        decision: "失败",
        reason: "没抓到岗位要求，跳过以免误判",
        result: "未沟通",
        jobId: jobId
      });
      log(label + " ⚠ 没抓到岗位要求，跳过以免误判");
      return false;
    }

    var payload = {
      jobId: jobId,
      title: title,
      salary: salary,
      description: description,
      url: location.href,
      index: index
    };
    var verdict = await requestJudge(payload);
    if (!isAlive(runId) || (verdict && verdict.cancelled)) {
      addResult({
        title: title,
        salary: salary,
        decision: "已停止",
        reason: "模型返回前已停止，结果丢弃",
        result: "未沟通",
        jobId: jobId
      });
      log(label + " 已停止：判定结果丢弃，未发起沟通。");
      return false;
    }
    if (!verdict || !verdict.match) {
      state.stats.skipped++;
      updateStats();
      var reason = (verdict && verdict.reason) || "判定未通过";
      addResult({
        title: title,
        salary: salary,
        decision: "跳过",
        reason: reason,
        result: "未沟通",
        jobId: jobId
      });
      log(label + " ❌ 跳过：" + reason);
      return false;
    }

    log(label + " ✅ 通过：" + verdict.reason);
    var chatBtn = getCardChatButton(liveCard);
    if (!chatBtn || !isGreetButton(chatBtn.textContent)) {
      var detailBtn = null;
      var detailRoot = findDetailRoot();
      if (detailRoot) {
        var candidates = detailRoot.querySelectorAll("a.op-btn-chat, .btn-startchat, a[href*='chat']");
        for (var i = 0; i < candidates.length; i++) {
          if (isGreetButton(candidates[i].textContent)) {
            detailBtn = candidates[i];
            break;
          }
        }
      }
      if (detailBtn) chatBtn = detailBtn;
    }
    if (!chatBtn) {
      state.stats.failed++;
      updateStats();
      addResult({
        title: title,
        salary: salary,
        decision: "失败",
        reason: "未找到“立即沟通”按钮",
        result: "未沟通",
        jobId: jobId
      });
      log(label + " 未找到“立即沟通”按钮，可能页面结构已变化。");
      return false;
    }
    if (!isGreetButton(chatBtn.textContent)) {
      state.stats.skipped++;
      updateStats();
      addResult({
        title: title,
        salary: salary,
        decision: "跳过",
        reason: "按钮文案为“" + normalizeBtnText(chatBtn.textContent) + "”",
        result: "未沟通",
        jobId: jobId
      });
      log(label + " 按钮文案为“" + normalizeBtnText(chatBtn.textContent) + "”，跳过。");
      return false;
    }
    if (!isAlive(runId)) {
      log(label + " 已停止，未点击沟通。");
      return false;
    }

    var before = normalizeBtnText(chatBtn.textContent);
    simulateClick(chatBtn);
    var ok = await waitApplyResult(before, chatBtn, 5000);
    if (ok) {
      state.stats.greeted++;
      markContacted(jobId);
      updateStats();
      addResult({
        title: title,
        salary: salary,
        decision: "通过",
        reason: verdict.reason,
        result: "已发起沟通",
        jobId: jobId
      });
      log(label + " 沟通已发起。");
      return true;
    }
    state.stats.failed++;
    updateStats();
    addResult({
      title: title,
      salary: salary,
      decision: "失败",
      reason: "沟通结果未知：没检测到按钮变化或成功提示",
      result: "结果未知",
      jobId: jobId
    });
    log(label + " 沟通结果未知：没检测到按钮变化或成功提示。");
    return false;
  }

  // ---------------- 运行控制 ----------------

  async function start() {
    if (state.disposed) return;
    if (state.running) {
      log("任务已在运行，忽略重复启动。");
      return;
    }
    if (!state.bridge && !state.testBridge) {
      for (var wait = 0; wait < 20 && !state.bridge && !state.testBridge; wait++) {
        await delay(150);
      }
    }
    if (!isBossPage() || !isJobListPage()) {
      log("当前不是 BOSS 职位列表页，请先打开 www.zhipin.com/web/geek/jobs。");
      notifyState("当前页面不支持");
      return;
    }
    if (!state.bridge && !state.testBridge) {
      log("桌面桥接尚未连接，无法调用 Python 侧模型。");
      notifyState("桥接未连接");
      return;
    }
    ensurePanel();
    var cards = getJobCards();
    if (!cards.length) {
      log("页面上没有找到职位卡片，请确认职位列表已加载。");
      notifyState("没有岗位卡片");
      return;
    }
    state.running = true;
    state.runId++;
    var runId = state.runId;
    state.stats = { greeted: 0, skipped: 0, failed: 0 };
    updateStats();
    var maxJobs = Math.max(1, Math.min(50, Number(state.config.maxJobs) || 10));
    var interval = state.config.testMode
      ? Math.max(0, Number(state.config.interval) || 0)
      : Math.max(800, Number(state.config.interval) || 2500);
    var total = Math.min(cards.length, maxJobs);
    log("开始投递：共 " + cards.length + " 张卡片，本次最多处理 " + total + " 个。");
    notifyState("投递中");

    for (var i = 0; i < total; i++) {
      if (!isAlive(runId)) break;
      try {
        await processOneJob(cards[i], i, total, runId);
      } catch (e) {
        state.stats.failed++;
        updateStats();
        log("处理第 " + (i + 1) + " 个岗位出错：" + e.message);
      }
      if (!isAlive(runId)) break;
      await delay(interval);
    }
    if (isAlive(runId)) {
      state.running = false;
      state.runId++;
      log(
        "本次运行结束：沟通 " +
          state.stats.greeted +
          "，跳过 " +
          state.stats.skipped +
          "，失败 " +
          state.stats.failed +
          "。"
      );
      notifyState("已结束");
    }
  }

  function stop(reason) {
    if (!state.running) {
      log("当前没有运行中的任务。");
      setPanelStatus("未运行");
      return;
    }
    state.running = false;
    state.runId++;
    cancelPending(reason || "已停止");
    log("已停止：" + (reason || "用户停止") + "。未完成的判定结果不会再触发沟通。");
    notifyState("已停止");
  }

  function updateConfig(config) {
    state.config = Object.assign({}, state.config, config || {});
  }

  // ---------------- 路由切换 ----------------

  var lastPageKey = pageKey();

  function handleRouteChange() {
    var key = pageKey();
    if (key === lastPageKey) return;
    lastPageKey = key;
    if (state.running) stop("页面已切换");
    removePanel();
    ensurePanel();
    log("页面切换到：" + key);
    if (key === "job-list") setPanelStatus("就绪");
  }

  function watchRoute() {
    ["pushState", "replaceState"].forEach(function (name) {
      var original = history[name];
      if (typeof original !== "function") return;
      history[name] = function () {
        var result = original.apply(this, arguments);
        setTimeout(handleRouteChange, 80);
        return result;
      };
    });
    window.addEventListener("popstate", function () {
      setTimeout(handleRouteChange, 80);
    });
    var lastHref = location.href;
    var observer = new MutationObserver(function () {
      if (location.href !== lastHref) {
        lastHref = location.href;
        setTimeout(handleRouteChange, 80);
      }
    });
    try {
      observer.observe(document.documentElement, { subtree: true, childList: true });
    } catch (e) {}
  }

  function dispose() {
    state.disposed = true;
    state.running = false;
    state.runId++;
    cancelPending("助手重新加载");
    removePanel();
    if (watchdog) {
      clearInterval(watchdog);
      watchdog = null;
    }
  }

  var api = {
    version: VERSION,
    start: start,
    stop: stop,
    updateConfig: updateConfig,
    dispose: dispose,
    isReady: function () {
      return !!(state.bridge || state.testBridge);
    },
    isRunning: function () {
      return !!state.running;
    },
    getState: function () {
      return {
        running: state.running,
        runId: state.runId,
        stats: Object.assign({}, state.stats),
        results: state.results.slice(-50),
        logs: state.logs.slice(-50),
        page: pageKey()
      };
    },
    getCardSalary: getCardSalary,
    getCardJobId: getCardJobId,
    ping: function () {
      ensurePanel();
      setPanelStatus(state.running ? "投递中" : "就绪");
    }
  };

  window.__bossDesktopAgent = api;

  if (isBossPage()) {
    if (document.body) {
      ensurePanel();
    } else {
      document.addEventListener("DOMContentLoaded", ensurePanel, { once: true });
    }
    connectBridge(0);
    watchRoute();
    watchdog = setInterval(function () {
      if (state.disposed) return;
      if (!document.getElementById(PANEL_ID)) ensurePanel();
    }, 3000);
    log("BOSS 桌面助手 v" + VERSION + " 已注入。");
  }
})();
