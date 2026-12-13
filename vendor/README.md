# vendor

`boss-quick-apply.user.js` 是上一轮工作产出的 **v2.4.0.1** 基线脚本，来源为
`https://hyglgithub.github.io/boss-delivery-assistant/` 对应开源项目。

它包含原 Tampermonkey 版本的完整面板、聊天页跟进和设置逻辑，保留在这里用于对照和后续升级。实际注入 PyQt 页面的是 `assets/boss_agent.js`：只保留职位列表的卡片读取、详情关联、薪资判定和立即沟通流程，并把 `GM_xmlhttpRequest` 换成 QWebChannel → Python 异步请求。
