/* ccbupt-killcourse · 浏览器控制台抢课脚本（北邮世纪学院教务系统 / URP 新版 /student/courseSelect 接口）
 *
 * 用法：
 *   1. 电脑 Chrome 打开 https://xsjw.vpn.ccbupt.com.cn/login ，手机企业微信扫码登录
 *      进入左侧「选课管理」→「选课」（选课开放后页面里会有 tokenValue；未开放时页面显示开始时间）
 *   2. F12 → Console（控制台），修改下面 CFG，整段粘贴回车（若提示不能粘贴，先输入 allow pasting 回车）
 *   3. 停止：控制台执行 __ccbuptStop()
 *
 * 说明：默认会把 CFG.targets 里所有目标都抢到为止（全部成功才结束），中途成功一门会继续下一门。
 *   只想要其中一门时，控制台执行 __ccbuptStop() 或只填一个目标即可。
 *   脚本直接调用教务系统自己的接口（fetch，自动带当前登录 Cookie）：
 *   - 选课首页  GET  /student/courseSelect/courseSelect/index        （取 tokenValue）
 *   - 课程列表  POST /student/courseSelect/schoolCourse/courseList  （校任选课，其它分类见 CATS）
 *   - 提交选课  POST /student/courseSelect/selectCourse/checkInputCodeAndSubmit
 *   - 课表回调  GET  /student/courseSelect/thisSemesterCurriculum/index → POST .../ajaxStudentSchedule/curr/callback（取培养方案号与已选复核）
 */
(() => {
  'use strict';

  const CFG = {
    category: 'school',   // school 校任选课（默认）/ plan 方案选课 / department 系任选课 / free 自由选课
    intervalMs: 2000,     // 重试间隔毫秒（2 秒一次，串行单发，别设太小以免压网关/被限流）
    verifyAfterSelect: true,
    targets: [
      // 精确填 kcId（课程号_课序号，先跑 python main.py list 导出的第一列），推荐
      // { kcId: 'x2.xx4064_01' },
      // 或填课程名关键词（匹配到多个教学班时会提示并停止，不会乱选）
      // { kcm: '中外音乐赏析' },
    ],
  };

  const CATS = {
    school: { path: 'schoolCourse', dealType: '3', params: () => ({ searchtj: '', xq: '0', jc: '0', kclbdm: '' }) },
    department: { path: 'departCourse', dealType: '4', params: () => ({ searchtj: '', xq: '0', jc: '0', kclbdm: '' }) },
    plan: { path: 'planCourse', dealType: '2', params: (p) => ({ fajhh: p.fajhh || '', jhxn: p.jhxn || '', kcsxdm: '', kch: '', kcm: '', kclbdm: '', xqh: '', xq: '0', jc: '0' }) },
    free: { path: 'freeCourse', dealType: '5', params: () => ({ kkxsh: '', kch: '', kcm: '', skjs: '', xq: '0', jc: '0', kclbdm: '' }) },
  };

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const log = (...a) => console.log('%c[抢课 ' + new Date().toLocaleTimeString() + ']', 'color:#0a0', ...a);
  const warn = (...a) => console.warn('[抢课 ' + new Date().toLocaleTimeString() + ']', ...a);

  const state = { stop: false, token: '', plan: { fajhh: '', jhxn: '' }, pending: CFG.targets.map((t) => Object.assign({}, t)) };
  window.__ccbuptStop = () => { state.stop = true; log('已停止'); };

  function extractToken(html) {
    const tag = (html.match(/<input\b[^>]*>/gi) || []).find((t) => t.includes('tokenValue'));
    if (tag) { const m = tag.match(/value\s*=\s*["']([^"']*)["']/i); if (m && m[1].trim()) return m[1].trim(); }
    const m = html.match(/tokenValue["']?\s*[:=]\s*["']([^"']+)["']/);
    return m ? m[1].trim() : '';
  }
  function extractOpenTime(html) {
    const plain = html.replace(/<[^>]+>/g, ' ').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/\s+/g, ' ');
    const m = plain.match(/当前选课阶段将在\s*[<《]+\s*([^<>《》]+?)\s*[>》]+\s*开始/);
    return m ? m[1].trim() : '';
  }
  function encodeKcms(c) { // 逐字符 unicode 码点 + 逗号
    return Array.from(`${c.kcm}(${c.kch}_${c.kxh})`).map((ch) => ch.codePointAt(0) + ',').join('');
  }
  function parseJsonSafe(text) {
    try { return JSON.parse(text); } catch (e) {}
    try { return JSON.parse(text.replace(/&quot;/g, '"')); } catch (e) {}
    const i = text.search(/[\[{]/); if (i >= 0) { try { return JSON.parse(text.slice(i)); } catch (e) {} }
    return null;
  }
  async function getText(url) {
    const r = await fetch(url, { credentials: 'include' });
    if (r.redirected && /\/login|wwopen|work\.weixin/i.test(r.url)) throw new Error('会话已失效，请重新登录');
    return await r.text();
  }
  async function postForm(url, obj, json) {
    const r = await fetch(url, {
      method: 'POST', credentials: 'include',
      headers: { 'X-Requested-With': 'XMLHttpRequest', 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8' },
      body: new URLSearchParams(obj).toString(),
    });
    const text = await r.text();
    return json ? parseJsonSafe(text) : text;
  }

  async function loadPlan() {
    const page = await getText('/student/courseSelect/thisSemesterCurriculum/index');
    const m = page.match(/url:\s*["'](\/student\/courseSelect\/thisSemesterCurriculum\/[^"']+\/ajaxStudentSchedule\/curr\/callback)["']/)
      || page.match(/["'](\/student\/[^"']*ajaxStudentSchedule[^"']*callback)["']/);
    if (!m) { warn('课表页里没找到回调地址，跳过上下文'); return { timetable: null }; }
    const data = await postForm(m[1], {}, true);
    state.plan.fajhh = (data && (data.programPlanNumber || '')) || state.plan.fajhh || '';
    return { timetable: data || null };
  }
  function selectedFromTimetable(tt) {
    const out = [];
    if (!tt || !Array.isArray(tt.xkxx)) return out;
    for (const g of tt.xkxx) {
      const vals = Array.isArray(g) ? g : Object.values(g || {});
      for (const c of vals) {
        if (!c || typeof c !== 'object') continue;
        const kch = c.courseNum || c.courseNumber || c.kch || (c.id && c.id.coureNumber) || '';
        const kxh = c.classNum || c.classNumber || c.kxh || (c.id && c.id.coureSequenceNumber) || '';
        if (kch) out.push({ kch, kxh, kcm: (c.courseName || c.kcm || '').replace('#@urp001@#', "'") });
      }
    }
    return out;
  }

  function pick(obj, keys) { for (const k of keys) { if (obj[k] !== undefined && obj[k] !== null && obj[k] !== '') return obj[k]; } return ''; }
  function normalize(o) {
    const kch = String(pick(o, ['kch', 'courseNum', 'courseNumber']));
    const kxh = String(pick(o, ['kxh', 'classNum', 'classNumber']));
    const kcm = String(pick(o, ['kcm', 'courseName'])).replace('#@urp001@#', "'");
    if (!kch || !kxh || !kcm) return null;
    return {
      kcId: `${kch}_${kxh}`, kch, kxh, kcm,
      selId: `${kch}@${kxh}@${pick(o, ['zxjxjhh', 'termCode'])}`,
      js: String(pick(o, ['skjs', 'teacherName'])).replace(/\*/g, '').trim(),
      left: pick(o, ['bkskyl', 'remain']),
    };
  }
  async function fetchRows() {
    const cat = CATS[CFG.category];
    if (!cat) throw new Error('category 只能是 school/plan/department/free');
    const data = await postForm(`/student/courseSelect/${cat.path}/courseList`, cat.params(state.plan), true);
    const objs = [];
    if (data && typeof data === 'object') {
      for (const [k, v] of Object.entries(data)) {
        if (k.toLowerCase().startsWith('rw') && k.toLowerCase().includes('list')) {
          let p = v; if (typeof p === 'string') { try { p = JSON.parse(p); } catch (e) { continue; } }
          if (Array.isArray(p)) objs.push(...p);
        }
      }
    }
    return objs.map(normalize).filter(Boolean);
  }
  function match(rows, t) {
    if (t.kcId) return rows.filter((r) => r.kcId === t.kcId);
    if (t.kcm) return rows.filter((r) => r.kcm.includes(t.kcm));
    return [];
  }

  (async () => {
    if (!CFG.targets.length) { warn('请先在 CFG.targets 里填写目标（kcId 或 kcm）'); return; }
    log('初始化：读取培养方案上下文…');
    await loadPlan();
    log('培养方案号 fajhh =', state.plan.fajhh || '(未知)');

    // 先读选课首页：拿 token / 判断是否开放
    const html = await getText('/student/courseSelect/courseSelect/index');
    state.token = extractToken(html);
    log(state.token ? '选课已开放（已拿到 tokenValue）' : '选课尚未开放' + (extractOpenTime(html) ? '，教务提示 ' + extractOpenTime(html) + ' 开始' : ''));

    // 预锁定目标
    try {
      const rows = await fetchRows();
      for (const t of state.pending) {
        const ms = match(rows, t);
        if (ms.length === 1) {
          Object.assign(t, ms[0]);
          log(`目标锁定：${t.kcId} | ${t.kcm} | 教师=${t.js} | 课余量=${t.left}`);
        } else if (ms.length > 1) {
          warn(`目标 ${t.kcId || t.kcm} 匹配到 ${ms.length} 个教学班，请改用 kcId 精确指定`, ms.map((m) => `${m.kcId} ${m.kcm} ${m.js} 余=${m.left}`));
          t.skip = true;
        } else {
          log(`暂未在列表中匹配到 ${t.kcId || t.kcm}，循环中继续尝试`);
        }
      }
    } catch (e) { warn('预查询课程列表失败：', e.message); }
    state.pending = state.pending.filter((t) => !t.skip);

    const cat = CATS[CFG.category];
    let lastMsg = '', lastLog = 0;
    const status = (m) => { const now = Date.now(); if (m !== lastMsg || now - lastLog > 5000) { log('…', m); lastMsg = m; lastLog = now; } };

    while (!state.stop && state.pending.length) {
      try {
        if (!state.token) {
          const h = await getText('/student/courseSelect/courseSelect/index');
          const tk = extractToken(h);
          if (tk) { state.token = tk; log('检测到选课开放（拿到 tokenValue），开始提交'); }
          else if (extractOpenTime(h)) status('选课尚未开放（教务提示 ' + extractOpenTime(h) + ' 开始），等待开放');
          else status('选课尚未开放（首页没有 tokenValue），等待开放');
        }
        for (const t of [...state.pending]) {
          if (state.stop) break;
          if (!t.kcId) {
            const rows = await fetchRows();
            const ms = match(rows, t);
            if (ms.length === 1) { Object.assign(t, ms[0]); log(`目标锁定：${t.kcId} | ${t.kcm}`); }
            else if (ms.length > 1) { warn(`目标 ${t.kcm} 匹配多个教学班，请改用 kcId`, ms.map((m) => m.kcId)); state.pending = state.pending.filter((x) => x !== t); continue; }
            else { status('未在课程列表中找到目标'); continue; }
          }
          if (!state.token) { status('选课尚未开放，等待开放后自动提交'); continue; }

          t._n = (t._n || 0) + 1;
          log(`⚡ 提交选课：${t.kcId} | ${t.kcm}（第 ${t._n} 次）`);
          const res = await postForm('/student/courseSelect/selectCourse/checkInputCodeAndSubmit', {
            dealType: cat.dealType, kcIds: t.selId || t.kcId.split('_')[0] + '@' + t.kcId.split('_')[1] + '@',
            kcms: encodeKcms(t), fajhh: state.plan.fajhh || '', sj: '0_0', inputCode: '', tokenValue: state.token,
          }, true);
          const result = (res && res.result) || '';
          if (res && res.token) state.token = res.token;

          if (result === 'ok') {
            let ok = true;
            if (CFG.verifyAfterSelect) {
              try { const sel = selectedFromTimetable((await loadPlan()).timetable); ok = sel.some((x) => x.kch === t.kch && (!x.kxh || x.kxh === t.kxh)); }
              catch (e) { warn('复核失败：', e.message); }
            }
            if (ok) { log(`🎉 抢课成功：${t.kcId} ${t.kcm}（请到「选课结果」再确认）`); state.pending = state.pending.filter((x) => x !== t); continue; }
            status('教务提示成功但复核未找到，继续尝试');
          } else if (/已经选过|已选该课程|已经选择/.test(result)) {
            log(`🎉 已存在该课程：${t.kcId} ${t.kcm}`); state.pending = state.pending.filter((x) => x !== t); continue;
          } else if (/tokenValue|令牌/i.test(result)) {
            warn('token 失效：', result); state.token = '';
            try { state.token = extractToken(await getText('/student/courseSelect/courseSelect/index')); } catch (e) {}
          } else if (/课程不存在|课序号不存在|时间冲突|不允许选课|已过截止时间|已结束/.test(result)) {
            warn(`❌ 硬性失败，停止该目标：${result}`); state.pending = state.pending.filter((x) => x !== t);
          } else {
            status('未成功：' + (result || '(空)'));
          }
        }
      } catch (e) {
        warn('本轮出错：', e.message);
        if (/会话已失效|登录/.test(e.message)) { warn('请重新登录后刷新页面再运行脚本'); break; }
      }
      if (!state.stop && state.pending.length) await sleep(CFG.intervalMs);
    }
    log(state.pending.length ? '已结束（仍有未成功目标，可重新运行）' : '全部目标已完成');
  })();
})();
