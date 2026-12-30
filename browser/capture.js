/* ccbupt-killcourse · 抓包辅助脚本
 *
 * 用途：页面改版 / 接口不一致时，快速拿到系统真实请求（URL、表单、响应）。
 *
 * 用法：
 *   1. 企业微信扫码登录后，打开教务系统「选课管理 → 选课」页面
 *   2. F12 → Console，整段粘贴回车（提示“抓包已开启”）
 *   3. 手动点一次「查询」或选一门课点「提交/选课」
 *   4. 控制台执行 __dump()  → 最近 50 条请求自动复制到剪贴板，粘贴发给维护者即可
 *      （也可以用 __reqs() 直接查看；__ccbuptStopCapture() 关闭抓包）
 */
(() => {
  if (window.__ccbuptCaptureInstalled) {
    console.log('抓包已在运行：操作页面后执行 __dump() 即可');
    return;
  }
  window.__ccbuptCaptureInstalled = true;
  const hist = (window.__ccbuptHist = []);
  const push = (rec) => { hist.push(rec); if (hist.length > 50) hist.shift(); };

  // 拦截 fetch
  const origFetch = window.fetch;
  window.fetch = async function (input, init) {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    const method = (init && init.method) || (input && input.method) || 'GET';
    let body = init && init.body;
    if (body && typeof body !== 'string') { try { body = String(body); } catch (e) { body = '[body]'; } }
    const rec = { type: 'fetch', method, url, body: body || null, time: new Date().toLocaleTimeString() };
    push(rec);
    try {
      const resp = await origFetch.apply(this, arguments);
      rec.status = resp.status;
      try {
        const clone = resp.clone();
        clone.text().then((t) => { rec.response = (t || '').slice(0, 4000); }).catch(() => {});
      } catch (e) { /* ignore */ }
      return resp;
    } catch (e) {
      rec.error = String(e);
      throw e;
    }
  };

  // 拦截 XMLHttpRequest
  const XO = XMLHttpRequest.prototype.open;
  const XS = XMLHttpRequest.prototype.send;
  const XH = XMLHttpRequest.prototype.setRequestHeader;
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__rec = { type: 'xhr', method, url, headers: {}, body: null, time: new Date().toLocaleTimeString() };
    return XO.apply(this, arguments);
  };
  XMLHttpRequest.prototype.setRequestHeader = function (k, v) {
    if (this.__rec) this.__rec.headers[k] = v;
    return XH.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function (body) {
    const rec = this.__rec;
    if (rec) {
      rec.body = body || null;
      this.addEventListener('loadend', () => {
        rec.status = this.status;
        rec.response = (this.responseText || '').slice(0, 4000);
      });
    }
    return XS.apply(this, arguments);
  };

  window.__reqs = () => hist;
  window.__dump = () => {
    const s = JSON.stringify(hist, null, 2);
    try {
      copy(s);
      console.log('已复制 ' + hist.length + ' 条请求到剪贴板，直接粘贴发出即可');
    } catch (e) {
      console.log(s);
    }
    return hist.length;
  };
  window.__ccbuptStopCapture = () => {
    window.fetch = origFetch;
    XMLHttpRequest.prototype.open = XO;
    XMLHttpRequest.prototype.send = XS;
    XMLHttpRequest.prototype.setRequestHeader = XH;
    window.__ccbuptCaptureInstalled = false;
    console.log('抓包已关闭');
  };
  console.log('抓包已开启：请手动点一次「查询」或「提交/选课」，然后执行 __dump()');
})();
