# ccbupt-killcourse

北邮世纪学院（ccbupt）URP 新版教务系统辅助脚本：定时抢课 / 蹲课（余量监控）/ 课程导出 / 选课结果复核 / 退课。

> 使用前请先阅读 [DISCLAIMER.md](DISCLAIMER.md)。本项目与学校官方无关，仅供个人学习与技术交流。

---

## 使用说明

### 1. 准备 Cookie

教务入口 `https://xsjw.vpn.ccbupt.com.cn/login` 由企业微信 SSO + vone 网关保护，没有免登录接口。可用方式：

1. 电脑 Chrome 打开登录页 → 手机企业微信扫码确认 → 进入教务系统；
2. 按 `F12` → 「网络 / Network」→ 刷新页面 → 点列表最上面一条 `xsjw.vpn.ccbupt.com.cn` 的请求；
3. 「标头 / Headers」→「请求标头 / Request Headers」→ 复制 `Cookie:` 整行（形如 `topafasfasfassession_id=...; ...; JSESSIONID=...; selectionBar=...`）。

把 `config.example.json` 复制为 `config.json`，把 Cookie 填进 `cookies`（或存成 `cookie.txt` 填 `cookie_file`）。

注意：
- Cookie 是会话凭据，**不要提交到 Git、不要发群**；
- **同一账号只能有一个有效会话**：脚本在跑时不要在手机企业微信工作台或别的浏览器标签再打开教务，会把脚本顶下线；
- 会话实测大约几十分钟空闲即失效；`grab` 运行期间会持续请求保持活跃，重新登录后复制新 Cookie 即可。复制前确认新 Cookie 的 `JSESSIONID` 与旧的不同。

### 2. 常用命令

```powershell
python main.py probe -c config.json            # 检查 Cookie、选课是否开放、已选/选课结果、课程列表
python main.py list -c config.json             # 导出校任选课列表 course_list.csv / course_list.json
python main.py list -c config.json -k 音乐      # 按关键词筛选课程
python main.py enrolled -c config.json         # 查看下学期选课结果（已选课程）
python main.py grab -c config.json             # 抢课：到 start_time 后循环提交，直到全部完成
python main.py wait -c config.json             # 蹲课：较大间隔轮询余量，有人退课就自动选
python main.py drop -c config.json             # 退课：courses 里写成 { "kcId": "...", "action": "drop" }
```

`--debug` 可打印每次请求与教务返回原文；`--category` 可临时切换选课分类。

### 3. 填目标课程

`list` 导出的第一列 `kcId`（`课程号_课序号`）最精确，推荐直接填进 `config.json` 的 `courses`：

```json
"courses": [
  { "kcId": "x2.xx5062_01" }
]
```

也支持 `{ "kcm": "创造性思维" }` 按课程名关键词匹配；匹配到多个教学班会列出候选并停止，不会乱选。

**选课规则提醒**：公选课（校任选课组）**每人每学期只能选 1 门**。想"抢到其中任意一门就停"，请把 `one_of` 设为 `true`；设为 `false` 时会尝试把 `courses` 全部选上，其余会被教务以"超过该课程课组本学期允许修读的最高门数"拒绝（脚本会识别为硬性失败并停止该目标）。不打算上的课务必在截止时间前退掉（否则按 0 分计）。

### 4. 抢课流程（脚本实际做了什么）

1. 读取选课首页与「选课结果（下学期已选）」，**已在结果里的目标自动跳过**；
2. 到 `start_time`（留空则立即）后：首页出现 `tokenValue` 即视为选课开放；未开放或已截止会提示并等待；
3. 每轮按 `interval_ms`（默认 2000ms）串行尝试每个未成功目标，走完整三步：
   - `POST checkInputCodeAndSubmit`（返回 `ok` 只表示校验通过，还会轮换 token）；
   - `POST selectCourses/waitingfor`（教务排队）；
   - 轮询 `POST selectResult/query` 拿**真实结果文案**；
4. 按文案判定：含「选课成功」→ 再去选课结果复核，确认在已选里才打印 🎉；「没有课余量/人数已满」等→继续重试；「已经选过」→视为成功；「超过了该课程课组本学期允许修读的最高门数」「时间冲突」「不允许选课」等→硬性失败，停止该目标；token 失效→自动重新取；
5. 全部目标成功（抓到了/硬性失败退出/被 Ctrl+C）后结束。

想定时开抢：在 `config.json` 设 `"start_time": "2026-12-29 12:00:00"`，提前几分钟启动 `grab` 挂着即可。

### 5. 配置项（config.json）

| 字段 | 默认 | 说明 |
|---|---|---|
| `base_url` | `https://xsjw.vpn.ccbupt.com.cn` | 网关域名（校内可改 `http://10.1.1.102`） |
| `cookies` / `cookie_file` | `""` | 浏览器复制的 Cookie 整行 / 存放 Cookie 的文本文件 |
| `category` | `school` | `school` 校任选课（公选课，3）/ `plan` 方案选课（2）/ `department` 系任选（4）/ `free` 自由选课（5） |
| `courses` | `[]` | 目标列表：`{kcId}` 或 `{kcm}`；退课加 `"action":"drop"`；可加 `"category"` 覆盖 |
| `start_time` | `""` | `YYYY-MM-DD HH:MM:SS`，到点才开始提交；留空立即开始 |
| `interval_ms` | `2000` | 提交/重试间隔毫秒（串行单发，建议 2000~3000，别设太小以免网关限流） |
| `wait.interval_sec` | `3` | `wait` 蹲课模式轮询间隔秒 |
| `one_of` | `false` | `true` = 任意一门成功即停止并取消剩余目标；`false` = 全部选上才结束 |
| `verify_after_select` | `true` | 成功后再查「选课结果」确认确实已选上 |
| `timeout` | `15` | 单请求超时秒（学校网关偶尔较慢，可设 20~25） |
| `insecure` | `false` | 跳过 HTTPS 证书校验（一般不需要） |
| `debug` | `false` | 打印每个请求/响应（等价于命令行 `--debug`） |

> 代码已内置 `@SECLEVEL=1`，用于兼容学校网关较老的 TLS 签名算法（否则 Python/OpenSSL 3 会报 `WRONG_SIGNATURE_TYPE`）。

### 6. 浏览器控制台脚本（可选，不想导出 Cookie 时用）

- `browser/grab.js`：登录后打开教务系统页面 → `F12` → Console → 改顶部 `CFG`（`category`、`intervalMs`、`targets`）→ 整段粘贴回车（Chrome 若拦截粘贴，先输入 `allow pasting` 回车）。它直接带当前页面 Cookie 调接口，停止执行 `__ccbuptStop()`。
- `browser/capture.js`：抓包辅助。粘贴后手动操作一次页面，再执行 `__dump()` 可获得最近 50 条请求（URL/表单/响应），用于接口变动时排查。

---

## 常见问题

**Q：提示「会话无效或已过期：被重定向到登录页」（302 到 open.work.weixin.qq.com）？**
Cookie 过期或被顶号。重新扫码登录，复制**最新请求**里的 Cookie（新会话的 `JSESSIONID` 一定与旧的不同；如果和旧的一样，说明复制到了 Network 里的旧记录）。同账号不要多处同时登录。

**Q：教务返回 `ok` 了，但选课结果里没有这门课？**
`checkInputCodeAndSubmit` 返回 `ok` 只表示校验通过，真实结果要看后续 `selectCourses/waitingfor` + `selectResult/query`。本工具已走完整三步并按真实文案判定；若仍显示未成功，以「选课管理 → 选课结果」页面为准。

**Q：提示「对不起，您选择的课程已经超过了该课程课组本学期允许修读的最高门数！」？**
校公选课课组每学期限选 1 门。先退掉已选的那门才能选新的；`courses` 填多门时把 `one_of` 设为 `true` 可避免多余提交。

**Q：为什么选课还没开始脚本就能拿到 `tokenValue` / 提前选上了？**
学校可能提前开放选课入口，以首页是否返回 `tokenValue` 为准；如果入口未开放，`grab` 会自动等待并在开放瞬间开始提交，`probe` 也会显示教务提示的开始时间。

**Q：提交时偶尔超时（20 秒无响应）或网关很慢？**
学校网关负载高时提交可能卡住。把 `timeout` 调大到 20~25，保持 `interval_ms` 在 2000~3000 之间串行请求即可；超时后脚本会自动重试。

**Q：`token 失效` 怎么办？**
脚本会自动重新抓选课首页拿新的 `tokenValue` 继续，无需手动处理。

**Q：课程列表为空 / 找不到目标课？**
分类可能不对：试 `--category plan`、`--category free`；或目标课不在当前选课阶段开放的分类里。

**Q：提示「匹配到 N 个教学班」？**
课程名匹配到多个班，改用 `kcId`（`list` 导出的第一列，形如 `x2.xx5064_01`）精确指定。

**Q：`SSL: WRONG_SIGNATURE_TYPE` 或证书错误？**
本工具已内置 `@SECLEVEL=1` 处理；仍报错可把 `insecure` 设为 `true` 临时跳过校验。

**Q：脚本在跑时我能在浏览器里点教务看吗？**
不建议。同一账号只允许一个会话，你在别处登录或某些操作会把脚本顶下线。建议浏览器停在选课页备用，由脚本操作；或直接让脚本跑完再看。

**Q：怎么查成绩/绩点？**
本工具不包含成绩查询功能；请在教务系统「信息查询 → 成绩查询 → 历年成绩」查看（成绩公布后才有数据）。

**Q：怎么停脚本 / 取消浏览器脚本？**
命令行按 `Ctrl+C`；`browser/grab.js` 在控制台执行 `__ccbuptStop()`。
