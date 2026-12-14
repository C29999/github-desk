/* BOSS 投递助手 · PyQt 桌面适配版
 *
 * 基线：boss-quick-apply.user.js v2.4.0.1（保留 getCardSalary / processOneJob
 * 的卡片关联思路）。桌面版把 GM_xmlhttpRequest 换成 QWebChannel → Python
 * QNetworkAccessManager，API Key 不进入网页。
 */
(function () {
  "use strict";

  var VERSION = "1.4.0-desktop";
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
        targetJobs: 10,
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
    if (!item || String(state.runId) !== String(runId)) return;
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
      else log("桌面桥接尚未连接，请稍后再试。");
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

  // BOSS kanzhun-mix 字体用 U+E031…U+E03A 显示 0…9。
  // 只转换已核实的十个字符，未知字形交给薪资规则拒绝。
  function readJobText(value) {
    return String(value || "").replace(/[\ue031-\ue03a]/g, function (digit) {
      return String(digit.charCodeAt(0) - 0xe031);
    }).replace(/[\u200b-\u200d\ufeff]/g, "").trim();
  }

  function cardTitle(card) {
    if (!card) return "未知职位";
    // .job-title 也包含 .job-salary，合并选择器会优先返回父节点。
    var el = card.querySelector(".job-name, .job-name-text") || card.querySelector(".job-title");
    if (el && el.textContent.trim()) return readJobText(el.textContent);
    return text(card.getAttribute("data-title") || "未知职位", 120);
  }

  /** 只读当前这张卡片的薪资，避免读到相邻卡片或尚未切换的详情区。 */
  function getCardSalary(card) {
    if (!card) return "";
    var field = card.querySelector(
      ".job-salary, .salary, .salary-text, [class*='salary'], [class*='Salary']"
    );
    if (field) {
      var direct = text(readJobText(field.innerText || field.textContent), 80);
      if (direct) return direct;
    }
    var lines = readJobText(card.innerText)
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
        var datasetId = card.dataset.jobid || card.dataset.jobId;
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
      if (card.dataset && card.dataset.lid) return card.dataset.lid;
      var title = cardTitle(card);
      var company = card.querySelector(".company-name, .company-info .name");
      if (title) {
        return [title, company ? company.textContent.trim() : "", getCardSalary(card)].join("|");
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
        ".job-sec-text, .position-name, .job-name, [class*='job-desc'], [class*='position-name'], h1"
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
    if (!root) return { title: "", description: "", jobId: "" };
    var title = "";
    var titleSelectors = [".position-name", ".job-name", "h1", ".job-title"];
    for (var i = 0; i < titleSelectors.length; i++) {
      var titleEl = root.querySelector(titleSelectors[i]);
      if (titleEl && titleEl.textContent.trim()) {
        title = readJobText(titleEl.textContent);
        break;
      }
    }
    var descEl = root.querySelector(
      ".job-sec-text, .job-detail-body .desc, .job-detail-section .text, .job-detail-box .text, [class*='job-desc'], .text"
    );
    var description = descEl ? descEl.innerText : "";
    var tags = root.querySelector(".job-label-list");
    if (tags) description = tags.innerText + "\n" + description;
    description = cleanDetail(readJobText(description));
    var jobId = "";
    if (root.dataset && root.dataset.jobid) jobId = String(root.dataset.jobid);
    if (!jobId) {
      var inner = root.querySelector("[data-jobid]");
      if (inner && inner.dataset && inner.dataset.jobid) jobId = String(inner.dataset.jobid);
    }
    if (!jobId) {
      var link = root.querySelector('a.more-job-btn[href*="job_detail/"], .job-name[href*="job_detail/"]');
      if (link) {
        var match = (link.getAttribute("href") || "").match(/job_detail\/([^.\/?#]+)\.html/);
        if (match) jobId = match[1];
      }
    }
    return {
      title: title,
      description: description,
      jobId: jobId,
      root: root,
      salary: jobId ? "" : getCardSalary(root.querySelector(".job-detail-header") || root)
    };
  }

  function matchesDetail(detail, jobId, title, salary) {
    if (!detail.root) return false;
    if (detail.jobId) return detail.jobId === jobId;
    // 无 ID 时要求唯一的标题+薪资组合，防止同名卡片串岗。
    if (!detail.title || detail.title !== title || !salary || detail.salary !== salary) return false;
    return getJobCards().filter(function (card) {
      return cardTitle(card) === title && getCardSalary(card) === salary;
    }).length === 1;
  }

  async function waitForDetail(title, salary, jobId, runId) {
    var deadline = Date.now() + 3500;
    while (Date.now() < deadline && isAlive(runId)) {
      var detail = readDetail();
      if (matchesDetail(detail, jobId, title, salary)) return detail;
      await delay(120);
    }
    return null;
  }

  function detailChatButton(root) {
    if (!root) return null;
    var buttons = root.querySelectorAll(
      ".op-btn-chat, .btn-startchat, .start-chat-btn, .job-detail-op a, .job-detail-op button, [ka*='job-detail-chat']"
    );
    return Array.from(buttons).find(function (btn) {
      return btn.getClientRects().length && (isAlreadyGreeted(btn.textContent) || isGreetButton(btn.textContent));
    });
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

  var CHAT_DIALOG = [
    ".zp-start-chat-greet-dialog", ".zp-start-chat-block-dialog", ".greet-boss-pop",
    ".greet-boss-dialog", ".dialog-wrap", ".dialog-container", '[role="dialog"]'
  ].join(", ");
  var CHAT_SUCCESS = /已向BOSS发送(?:了)?消息|沟通成功|已发送|已投递|已沟通|打招呼成功|发送成功/i;

  function isVisible(el) {
    if (!el || !el.isConnected || !el.getClientRects().length || isOwnElement(el)) return false;
    var style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.opacity !== "0";
  }

  function visibleDialogs() {
    return Array.from(document.querySelectorAll(CHAT_DIALOG)).filter(isVisible);
  }

  function successToast() {
    return Array.from(document.querySelectorAll(".toast, .message-tip, .ui-tip, [class*='toast']"))
      .find(function (el) {
        return isVisible(el) && CHAT_SUCCESS.test(normalizeBtnText(el.innerText));
      });
  }

  function dialogConfirmsSend(dialog) {
    // 只读标题，避免把招呼语、提示正文或“继续沟通”按钮误当成成功。
    var heading = dialog.querySelector(
      ".zp-start-chat-greet-header, .dialog-title, .dialog-header, [role='heading'], h2, h3"
    );
    var title = heading ? heading.innerText : (dialog.innerText || "").trim().split("\n")[0];
    return CHAT_SUCCESS.test(normalizeBtnText(title));
  }

  async function stayOnList(dialog, runId) {
    var stay = Array.from(dialog.querySelectorAll("a, button, [role='button'], .cancel-btn"))
      .find(function (btn) {
        return isVisible(btn) && normalizeBtnText(btn.innerText) === "留在此页";
      });
    if (!stay || !isAlive(runId)) return false;
    stay.click();
    for (var i = 0; i < 15 && isAlive(runId); i++) {
      await delay(100);
      if (!isVisible(dialog)) return true;
    }
    return false;
  }

  async function waitApplyResult(button, runId, oldToast) {
    var deadline = Date.now() + 8000;
    var confirmedAt = 0;
    while (Date.now() < deadline && isAlive(runId)) {
      var dialogs = visibleDialogs();
      var receipt = dialogs.find(dialogConfirmsSend);
      if (receipt) {
        var closed = await stayOnList(receipt, runId);
        return { ok: true, blocked: !closed };
      }
      // 按钮可能先变成“继续沟通”，稍后才显示成功弹窗。
      if (!confirmedAt) {
        var toast = successToast();
        if ((button.isConnected && isAlreadyGreeted(button.textContent)) ||
            (toast && toast !== oldToast)) confirmedAt = Date.now();
      }
      if (confirmedAt && Date.now() - confirmedAt >= 800 && !dialogs.length) break;
      await delay(100);
    }
    return { ok: !!confirmedAt, blocked: visibleDialogs().length > 0 };
  }

  function checkListReady() {
    if (!visibleDialogs().length) return true;
    stop("页面有未关闭的弹窗，请先核对消息并手动处理，再重新开始");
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
        JSON.stringify(Array.from(set).slice(-500))
      );
    } catch (e) {}
  }

  // ---------------- 单个岗位 ----------------

  var DUPLICATE = "duplicate";

  async function processOneJob(card, index, total, runId) {
    if (!card || !isAlive(runId)) return false;
    var jobId = ensureCardId(card, index);
    var liveCard = findCardById(jobId) || card;
    var title = cardTitle(liveCard);
    var salary = getCardSalary(liveCard);
    var label = "[" + (index + 1) + "/" + total + "] " + title + (salary ? " · " + salary : "");
    log(label + " | 岗位标识 " + jobId + " | 卡片薪资 " + (salary || "未读到"));

    function duplicate(reason) {
      state.stats.skipped++;
      updateStats();
      addResult({ title: title, salary: salary, decision: "跳过", reason: reason, result: "未沟通", jobId: jobId });
      log(label + " 跳过：" + reason);
      return DUPLICATE;
    }
    if (isCardAlreadyGreeted(liveCard)) return duplicate("已沟通过");
    if (loadContacted().has(String(jobId))) return duplicate("本地记录已沟通过");

    try {
      liveCard.scrollIntoView({ behavior: "smooth", block: "center" });
    } catch (e) {}
    await delay(250);
    if (!isAlive(runId)) return false;
    simulateClick(liveCard);
    var detail = await waitForDetail(title, salary, jobId, runId);
    await delay(200);
    if (!isAlive(runId)) {
      log(label + " 已停止，未发起判定。");
      return false;
    }
    if (detail) {
      log(label + " 详情关联：" + (detail.jobId || "唯一标题和薪资匹配"));
    } else {
      log(label + " 详情未与本岗位关联，仅使用当前卡片");
    }
    var detailButton = detail && detailChatButton(detail.root);
    if (detailButton && isAlreadyGreeted(detailButton.textContent)) return duplicate("已沟通过");
    var description = detail ? detail.description : "";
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
    // 给桌面端已排队的停止事件留出处理时间，再重新读取卡片和按钮。
    await delay(150);
    if (!isAlive(runId)) {
      log(label + " 已停止，未点击沟通。");
      return false;
    }
    // 异步等待期间列表可能重新渲染，用户也可能切换了右侧岗位。
    var current = findCardById(jobId);
    var latest = readDetail();
    var bound = matchesDetail(latest, jobId, title, salary);
    var detailBtn = bound ? detailChatButton(latest.root) : null;
    var chatBtn = getCardChatButton(current);
    var skipReason = "";
    if (!current || title !== cardTitle(current) || salary !== getCardSalary(current)) {
      skipReason = "卡片已变化，取消沟通";
    } else if (isCardAlreadyGreeted(current) || (detailBtn && isAlreadyGreeted(detailBtn.textContent))) {
      return duplicate("已沟通过");
    } else if (!chatBtn || !isGreetButton(chatBtn.textContent)) {
      if (!bound) skipReason = "详情未与本岗位关联，取消沟通";
      chatBtn = detailBtn;
    }
    if (skipReason) {
      state.stats.skipped++;
      updateStats();
      addResult({ title: title, salary: salary, decision: "跳过", reason: skipReason, result: "未沟通", jobId: jobId });
      log(label + " 跳过：" + skipReason);
      return false;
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

    if (!checkListReady()) return false;
    if (!checkNationwide()) return false;
    var oldToast = successToast();
    simulateClick(chatBtn);
    var outcome = await waitApplyResult(chatBtn, runId, oldToast);
    var ok = outcome.ok;
    if (ok) markContacted(jobId);
    if (!isAlive(runId)) return ok;
    if (ok) {
      state.stats.greeted++;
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
      if (outcome.blocked) stop("消息已发送，成功弹窗未关闭，请手动选择“留在此页”");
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
    stop("请先在 BOSS 消息中核对本岗位，避免重复沟通");
    return false;
  }

  // ---------------- 运行控制 ----------------

  // 仅操作职位筛选栏，搜索历史、聊天记录等位置也有同名的“清空”。
  function findFilterReset() {
    var buttons = document.querySelectorAll(
      '.filter-condition [ka="empty-filter"], .filter-condition-inner .clear-search-btn'
    );
    return Array.from(buttons).find(function (el) {
      return isVisible(el) && normalizeBtnText(el.innerText) === "清空" &&
        !el.disabled && el.getAttribute("aria-disabled") !== "true";
    });
  }

  function unseenCards(seen) {
    var ids = new Set();
    return getJobCards().filter(function (card, index) {
      var id = ensureCardId(card, index);
      if (seen.has(id) || ids.has(id)) return false;
      ids.add(id);
      return true;
    });
  }

  function cityLabel() {
    return document.querySelector(".filter-condition .cur-city-label");
  }

  function nationwide() {
    var label = cityLabel();
    if (state.config.testMode && location.protocol === "file:") {
      return !label || normalizeBtnText(label.innerText) === "全国";
    }
    return label && normalizeBtnText(label.innerText) === "全国" &&
      new URLSearchParams(location.search).get("city") === "100010000";
  }

  function checkNationwide() {
    if (nationwide()) return true;
    stop("未确认全国范围，请打开 BOSS 职位页后重试");
    return false;
  }

  async function selectNationwide(runId) {
    if (nationwide()) return true;
    var deadline = Date.now() + 8000;
    var opened = false, selected = false;
    while (isAlive(runId) && Date.now() < deadline) {
      if (nationwide()) return true;
      var label = cityLabel();
      var option = Array.from(document.querySelectorAll(".city-select-dialog .city-list-hot li"))
        .find(function (el) { return isVisible(el) && normalizeBtnText(el.innerText) === "全国"; });
      if (option && !selected) {
        selected = true;
        option.click();
        log("已选择全国，等待职位列表更新。");
      } else if (!opened && !selected && isVisible(label) && normalizeBtnText(label.innerText) !== "全国") {
        opened = true;
        label.click();
      }
      await delay(150);
    }
    if (isAlive(runId)) checkNationwide();
    return false;
  }

  async function refreshJobs(seen, runId, duplicate) {
    // 滚动时列表可能已经自动追加了卡片，先保留这些岗位。
    var added = unseenCards(seen);
    if (!duplicate && added.length) return added;
    var reset = findFilterReset();
    if (!reset) {
      log("未找到职位筛选栏的“清空”按钮，" + (added.length ? "继续检查剩余岗位。" : "无法刷新岗位。"));
      return added;
    }
    if (!isAlive(runId) || !checkListReady()) return [];
    log((duplicate ? "遇到重复岗位" : "当前列表已检查完") + "，点击筛选栏“清空”刷新岗位。");
    reset.click();
    // 清空会把全国切回定位城市。等页面更新，重新选择全国后再读取卡片。
    await delay(500);
    if (!isAlive(runId) || !await selectNationwide(runId)) return [];
    var deadline = Date.now() + 8000;
    var lastIds = "";
    var stableSince = 0;
    while (isAlive(runId) && Date.now() < deadline) {
      await delay(200);
      if (!isAlive(runId)) return [];
      if (!nationwide()) {
        if (!await selectNationwide(runId)) return [];
        lastIds = "";
        continue;
      }
      var fresh = unseenCards(seen);
      var ids = fresh.map(getCardJobId).join("\n");
      if (ids !== lastIds) {
        lastIds = ids;
        stableSince = Date.now();
      } else if (fresh.length && Date.now() - stableSince >= 800) {
        return fresh;
      }
    }
    if (isAlive(runId)) log("刷新后未发现新岗位，停止换批。");
    return [];
  }

  async function start(runToken) {
    if (state.disposed) return;
    if (state.running) {
      log("任务已在运行，忽略重复启动。");
      return;
    }
    state.runId = runToken || state.runId + 1;
    var runId = state.runId;
    if (!state.bridge && !state.testBridge) {
      for (var wait = 0; wait < 20 && !state.bridge && !state.testBridge; wait++) {
        await delay(150);
        if (runId !== state.runId) return;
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
    state.running = true;
    state.stats = { greeted: 0, skipped: 0, failed: 0 };
    updateStats();
    if (!nationwide()) {
      if (!await selectNationwide(runId)) return;
      await delay(1000);
      if (!isAlive(runId) || !checkNationwide()) return;
    }
    var cards = getJobCards();
    if (!cards.length) {
      stop("页面上没有找到职位卡片，请确认职位列表已加载。");
      return;
    }
    var target = Math.max(1, Math.min(50, Number(state.config.targetJobs) || 10));
    var interval = state.config.testMode
      ? Math.max(0, Number(state.config.interval) || 0)
      : Math.max(800, Number(state.config.interval) || 2500);
    var total = cards.length;
    log("开始投递：已加载 " + total + " 个岗位，目标成功沟通 " + target + " 个。");
    notifyState("投递中");

    var seen = new Set();
    var batch = 1;
    while (isAlive(runId) && cards.length && state.stats.greeted < target) {
      total = cards.length;
      var duplicate = false;
      for (var i = 0; i < total; i++) {
        if (!isAlive(runId) || !checkNationwide() || !checkListReady()) break;
        var id = ensureCardId(cards[i], i);
        if (seen.has(id)) {
          duplicate = true;
          break;
        }
        seen.add(id);
        try {
          var result = await processOneJob(cards[i], i, total, runId);
          if (result === DUPLICATE) {
            duplicate = true;
            break;
          }
        } catch (e) {
          state.stats.failed++;
          updateStats();
          log("处理第 " + (i + 1) + " 个岗位出错：" + e.message);
        }
        if (!isAlive(runId) || state.stats.greeted >= target) break;
        if (i + 1 < total) await delay(interval);
      }
      if (!isAlive(runId) || state.stats.greeted >= target) break;
      try {
        cards = await refreshJobs(seen, runId, duplicate);
      } catch (e) {
        log("刷新职位列表失败：" + e.message);
        break;
      }
      if (!isAlive(runId) || !cards.length) break;
      batch++;
      log("第 " + batch + " 批待检查 " + cards.length + " 个岗位，累计沟通 " +
        state.stats.greeted + "/" + target + "。");
      await delay(interval);
    }
    if (isAlive(runId)) {
      state.running = false;
      var summary = state.stats.greeted >= target ? "已达到投递目标" : "已检查完当前列表，未达到目标";
      log(
        summary + "。本次运行结束：沟通 " +
          state.stats.greeted + "/" + target +
          "，跳过 " +
          state.stats.skipped +
          "，失败 " +
          state.stats.failed +
          "。"
      );
      notifyState(summary);
    }
  }

  function stop(reason) {
    if (!state.running) {
      state.runId++;
      log("当前没有运行中的任务。");
      setPanelStatus("未运行");
      return;
    }
    state.running = false;
    cancelPending(reason || "已停止");
    log("已停止：" + (reason || "用户停止") + "。未完成的判定结果不会再触发沟通。");
    notifyState("已停止");
    state.runId++;
  }

  function clearResults() {
    if (state.running) return;
    state.logs.length = 0;
    state.results.length = 0;
    state.stats = { greeted: 0, skipped: 0, failed: 0 };
    renderPanelLog();
    setPanelStatus("就绪");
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
    clearResults: clearResults,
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
