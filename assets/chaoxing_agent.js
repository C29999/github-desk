// 只在 Qt ApplicationWorld 中运行。页面不持有模型配置，也不能发起生成请求。
(() => {
    "use strict";
    if (location.protocol !== "https:" || !/(^|\.)chaoxing\.com$/i.test(location.hostname)
        || /^passport/i.test(location.hostname) || /login/i.test(location.pathname)) return;

    const all = (root, selector) => Array.from(root.querySelectorAll(selector));
    const shown = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
    const clean = s => (s || "").replace(/\s+/g, " ").trim();
    const text = el => clean(el && el.innerText);
    const first = (root, selector) => all(root, selector).find(shown);
    const ids = new WeakMap();
    let serial = 0;
    function id(el) {
        if (!ids.has(el)) ids.set(el, ++serial);
        return ids.get(el);
    }

    function content(el) {
        const copy = el.cloneNode(true);
        const nodes = all(el, "*");
        all(copy, "*").forEach((node, i) => {
            const original = nodes[i];
            if (node.matches("script,style,.asFlagBtn,input,button,textarea,svg,[hidden]") ||
                getComputedStyle(original).display === "none" || getComputedStyle(original).visibility === "hidden") {
                node.remove();
            } else if (node.matches("img")) {
                let value = node.alt;
                if (node.matches(".ans-latex-moudle[data]")) {
                    try {
                        value = decodeURIComponent(node.getAttribute("data"));
                        if (value.startsWith('"')) value = JSON.parse(value);
                        value = value.replace(/%u([\da-f]{4})/gi, (_, n) => String.fromCharCode(parseInt(n, 16)));
                    } catch (_) { value = node.alt; }
                }
                node.replaceWith(" " + (value || "〔图片〕") + " ");
            } else if (node.matches("br")) node.replaceWith(" ");
            else if (node.matches("p,div")) node.prepend(" ");
        });
        return clean(copy.textContent);
    }

    function question(root) {
        const title = first(root, ".mark_name,.stem_title,.question-title,.Zy_TItle,legend,h3");
        if (!title) return null;
        const stem = content(title);
        if (!stem) return null;
        let choices = all(root, ".answerBg,.Zy_ulTop > li").filter(shown);
        if (!choices.length) choices = all(root, '[role="radio"],[role="checkbox"],label').filter(
            el => shown(el) && (el.hasAttribute("role") || el.querySelector('input[type="radio"],input[type="checkbox"]')));
        const options = choices.map((el, i) => {
            const label = String.fromCharCode(65 + i);
            const value = content(first(el, ".answer_p,.after") || el);
            return label + ". " + value.replace(new RegExp("^" + label + "[、.． ]+"), "");
        });
        const kind = (stem.match(/单选|多选|判断|填空|简答|计算|论述|名词解释/) || [])[0] ||
            (choices.length ? (root.querySelector('[role=checkbox],input[type=checkbox]') ? "多选" : "单选") : "简答");
        const fields = all(root, 'textarea,input[type="text"],[contenteditable="true"],iframe')
            .filter(shown).map(el => el.tagName === "IFRAME" ?
                (el.contentDocument?.body?.isContentEditable ? el.contentDocument.body : null) : el)
            .filter(Boolean);
        const data = {id: id(root), kind, stem, options, blanks: fields.length};
        return {root, choices, fields, data};
    }

    function taskRows(doc) {
        const rows = [];
        const names = ".work-name,.workName,.exam-name,.examName,.title,.name,h3,h4,dt,td";
        for (const el of all(doc, "li,[role=listitem],tbody tr,.work-item,.exam-item,.workItem,.examItem")) {
            if (!shown(el)) continue;
            const full = text(el);
            const states = full.match(/待重做|待补交|未提交|已退回|未交卷|已交卷|未参加|已参加|待参加|待批阅|已完成|已批阅|已提交|已截止|未开始|进行中|已结束|缺考/g);
            if (!states || full.length > 800) continue;
            const table = el.closest("table");
            const headers = table ? Array.from(table.rows[0].cells, text) : [];
            const cell = name => text(el.cells && el.cells[headers.indexOf(name)]);
            const title = cell("考试名称") || cell("作业名称") || text(first(el, names)) ||
                clean(el.innerText.split("\n").find(s => s.trim()));
            const course = cell("课程名称") || cell("课程") || text(first(el, ".course-name,.courseName")) ||
                (full.match(/《([^》]+)》/) || [])[1];
            const times = (cell("截止时间") || cell("考试时间") || full).match(
                /(?:20\d\d[-/.年])?\d{1,2}[-/.月]\d{1,2}日?\s+\d{1,2}:\d{2}(?::\d{2})?/g) || [];
            const end = times.length > 1 || /截止|结束时间/.test(full) || cell("截止时间") ? times.pop() : "";
            if (title && (title !== full || end || times.length)) {
                rows.push({root: el, data: {id: id(el), kind: "任务", stem: title,
                    details: [course, ...new Set(states), end && "截止 " + end].filter(Boolean).join(" · ")}});
            }
        }
        return rows;
    }

    function read(doc = document) {
        if (!doc.body || first(doc, "input[type=password]")) return [];
        const selector = ".questionLi,.question-item,.TiMu,fieldset";
        const roots = all(doc, selector).filter(el => shown(el) && !el.parentElement.closest(selector));
        const questions = roots.map(question).filter(Boolean);
        for (const frame of all(doc, "iframe").filter(shown)) {
            if (frame.contentDocument && !frame.contentDocument.body?.isContentEditable) {
                questions.push(...read(frame.contentDocument));
            }
        }
        const items = questions.filter(item => item.choices);
        return items.length ? items : questions.concat(taskRows(doc));
    }

    function fill(item, answer) {
        const {choices, fields, data} = item;
        if (!answer || !answer.trim() || !choices) return false;
        if (choices.length) {
            const letters = answer.toUpperCase().replace(/[\s,，、]/g, "");
            if (!/^[A-Z]+$/.test(letters) || (data.kind !== "多选" && letters.length !== 1)) return false;
            const targets = Array.from(new Set(letters), c => choices[c.charCodeAt(0) - 65]);
            const selected = '.check,.checked,.selected,.active,.check_answer,.check_answer_dx,.check_answer_duo,.check_answer_pd,[aria-checked=true],[aria-disabled=true]';
            if (targets.some(el => !el) || choices.some(el =>
                el.matches(selected) || el.querySelector(selected + ',input:checked,input:disabled,button[type=submit]'))) return false;
            for (const el of targets) el.click();
            return true;
        }
        if (!fields.length || fields.some(el => el.disabled || el.readOnly ||
            clean(el.isContentEditable ? el.innerText : el.value))) return false;
        const parts = fields.length === 1 ? [answer] : answer.split("\n");
        if (parts.length !== fields.length || parts.some(s => !s.trim())) return false;
        fields.forEach((el, i) => {
            if (el.isContentEditable) el.innerText = parts[i];
            else el.value = parts[i];
            el.dispatchEvent(new Event("input", {bubbles: true}));
            el.dispatchEvent(new Event("change", {bubbles: true}));
        });
        return true;
    }

    let snapshot = "", version = 0;
    function scan() {
        const items = read();
        const rows = items.map(item => item.data);
        const key = JSON.stringify([location.href, rows]);
        if (snapshot !== key) {
            snapshot = key;
            version++;
        }
        return {items, rows, version};
    }
    window.cxStudy = {
        material(summary) {
            if (!document.body || first(document, "input[type=password]")) return "";
            const docs = [document];
            for (const doc of docs) {
                const selected = doc.getSelection()?.toString().trim();
                if (selected) return selected;
                for (const frame of all(doc, "iframe").filter(shown)) {
                    const inner = frame.contentDocument;
                    if (inner?.body && !inner.body.isContentEditable && !first(inner, "input[type=password]")) {
                        docs.push(inner);
                    }
                }
            }
            if (!summary) return "";
            const questions = read().filter(item => item.choices);
            if (questions.length) {
                return questions.map(({data}) => [data.stem, ...data.options].join("\n")).join("\n\n");
            }
            const articles = docs.flatMap(doc => all(doc,
                "article,.chapter-content,.chapterContent,.course-content,.ans-cc,.rich-text,.reading-content"
            )).filter(shown);
            return articles.map(el => el.innerText.trim()).sort((a, b) => b.length - a.length)[0] || "";
        },
        read() {
            const {rows, version} = scan();
            return {rows, version};
        },
        locate(key) {
            const item = read().find(x => x.data.id === key);
            if (item) item.root.scrollIntoView({block: "center"});
        },
        fill(expected, answers) {
            const state = scan();
            if (state.version !== expected) return -1;
            return state.items.filter(item => fill(item, answers[item.data.id])).length;
        }
    };
})();
