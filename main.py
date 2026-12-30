#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ccbupt-killcourse —— 北邮世纪学院 教务系统（URP 新版 /student/courseSelect 接口）抢课 / 蹲课 / 退课 工具

实际接口（由你抓到的 /student/courseSelect/courseSelect/index 确认）：
  - 选课首页      GET  /student/courseSelect/courseSelect/index        （HTML，含 tokenValue、fajhh、分类链接）
  - 课表/上下文   GET  /student/courseSelect/thisSemesterCurriculum/index → 回调 POST .../ajaxStudentSchedule/curr/callback
  - 课程列表      POST /student/courseSelect/{planCourse|schoolCourse|departCourse|freeCourse}/courseList
  - 选课提交      POST /student/courseSelect/selectCourse/checkInputCodeAndSubmit
                       dealType / kcIds(课程号@课序号@教学班) / kcms(unicode编码课程名) / fajhh / sj / inputCode / tokenValue
  - 退课          POST /student/courseSelect/delCourse/deleteOne      fajhh / kch / kxh / tokenValue
  - 选课结果页    GET  /student/courseSelect/courseSelectResult/index
  - tokenValue 每次提交后会返回新 token，需用新 token 继续；token 失效要重新从首页获取

流程参考：
  - Reversedeer/urp-academic-affairs-tools（同款新版 URP 的接口与字段解析）
  - wcomaqsw/indulge-in-study、43456-awa/njust-zijin-jwxt-auto-xk（URP 抢课思路）
  - Durden-T/BUPTtakeCourse、cr4n5/HDU-KillCourse（控制台脚本 / 定时 / 蹲课 / 限速）

依赖：仅 Python 3.8+ 标准库。
"""
from __future__ import annotations

import argparse
import csv
import html as html_lib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from html.parser import HTMLParser

UA_DEFAULT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

CATEGORY_ALIAS = {
    "school": "school", "校任选": "school", "校任选课": "school", "3": "school",
    "plan": "plan", "方案": "plan", "方案选课": "plan", "2": "plan",
    "department": "department", "系任选": "department", "4": "department",
    "free": "free", "自由选课": "free", "自由选择": "free", "5": "free",
}
CATEGORY_PATH = {"plan": "planCourse", "school": "schoolCourse",
                 "department": "departCourse", "free": "freeCourse"}
CATEGORY_DEAL_TYPE = {"plan": "2", "school": "3", "department": "4", "free": "5"}
CATEGORY_LABEL = {"plan": "方案选课", "school": "校任选课", "department": "系任选课", "free": "自由选课"}

DEFAULT_LIST_PARAMS = {
    "plan": {"fajhh": "", "jhxn": "", "kcsxdm": "", "kch": "", "kcm": "", "kclbdm": "", "xqh": "", "xq": "0", "jc": "0"},
    "school": {"searchtj": "", "xq": "0", "jc": "0", "kclbdm": ""},
    "department": {"searchtj": "", "xq": "0", "jc": "0", "kclbdm": ""},
    "free": {"kkxsh": "", "kch": "", "kcm": "", "skjs": "", "xq": "0", "jc": "0", "kclbdm": ""},
}

PATH_INDEX = "/student/courseSelect/courseSelect/index"
PATH_RESULT_INDEX = "/student/courseSelect/courseSelectResult/index"
PATH_RESULT_CALLBACK = "/student/courseSelect/thisSemesterCurriculum/callback"
PATH_TIMETABLE = "/student/courseSelect/thisSemesterCurriculum/index"
PATH_SUBMIT = "/student/courseSelect/selectCourse/checkInputCodeAndSubmit"
PATH_WAITINGFOR = "/student/courseSelect/selectCourses/waitingfor"
PATH_RESULT_QUERY = "/student/courseSelect/selectResult/query"
PATH_DELETE = "/student/courseSelect/delCourse/deleteOne"

CLOSED_MARKERS = ("当前选课阶段已过截止时间", "当前选课阶段已结束", "选课阶段已结束", "选课时间已结束")
TOKEN_ERR_MARKERS = ("tokenvalue无效", "tokenvalue已失效", "tokenvalue invalid", "tokenvalue expired",
                     "csrftoken", "csrf token", "csrf_token", "令牌无效", "令牌已失效")
ALREADY_MARKERS = ("已经选过", "已选该课程", "已经选了", "已经选择", "重复选课", "已选过")
PERM_FAIL_MARKERS = ("课程不存在", "课序号不存在", "时间冲突", "不允许选课", "选课阶段已结束",
                     "选课时间已结束", "已过截止时间", "学分上限", "超过上限",
                     "最高门数", "超过该课程课组", "超过课组", "只能选")

DEFAULT_CONFIG = {
    "base_url": "https://xsjw.vpn.ccbupt.com.cn",
    "cookies": "",
    "cookie_file": "",
    "user_agent": UA_DEFAULT,
    "category": "school",
    "interval_ms": 2000,
    "start_time": "",
    "timeout": 15,
    "insecure": False,
    "debug": False,
    "verify_after_select": True,
    "one_of": False,
    "wait": {"interval_sec": 3},
    "courses": [],
}


class SessionExpired(RuntimeError):
    """Cookie 失效：被网关重定向到登录页、被顶号（并发会话失效）或 401/403。"""


class TokenError(RuntimeError):
    """选课 token 失效，需要重新从选课首页获取。"""


class ApiError(RuntimeError):
    """接口返回异常。"""


def log(msg: str) -> None:
    print(time.strftime("[%H:%M:%S] ") + str(msg), flush=True)


def die(msg: str, code: int = 1):
    print("错误：" + str(msg), file=sys.stderr)
    sys.exit(code)


def deep_merge(base: dict, override: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def normalize_category(value: str) -> str:
    v = str(value or "").strip()
    if v.lower() in CATEGORY_ALIAS:
        return CATEGORY_ALIAS[v.lower()]
    if v in CATEGORY_ALIAS:
        return CATEGORY_ALIAS[v]
    return "school"


def load_config(path: str) -> dict:
    if not os.path.exists(path):
        die(f"找不到配置文件 {path}，请复制 config.example.json 为 config.json 后填写")
    with open(path, "r", encoding="utf-8-sig") as f:
        raw = json.load(f)
    cfg = deep_merge(DEFAULT_CONFIG, raw)
    cfg["category"] = normalize_category(cfg.get("category"))
    if not cfg.get("cookies") and os.environ.get("CCBUPT_COOKIE"):
        cfg["cookies"] = os.environ["CCBUPT_COOKIE"]
    return cfg


def parse_cookie_text(text: str) -> dict:
    """支持：Cookie 请求头行 / Netscape cookies.txt / JSON 对象。"""
    text = (text or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            return {str(k): str(v) for k, v in json.loads(text).items()}
        except Exception:
            pass
    cookies = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("["):
            continue
        if "\t" in line:  # Netscape 格式
            parts = line.split("\t")
            if len(parts) >= 7:
                cookies[parts[5].strip()] = parts[6].strip()
            continue
        for part in line.split(";"):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip():
                    cookies[k.strip()] = v.strip()
    return cookies


def load_cookies(cfg: dict) -> dict:
    text = cfg.get("cookies") or ""
    path = cfg.get("cookie_file") or ""
    if path:
        if not os.path.exists(path):
            die(f"cookie_file 不存在：{path}")
        with open(path, "r", encoding="utf-8-sig") as f:
            text = f.read()
    return parse_cookie_text(text)


def decode_bytes(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", "replace")


def parse_json_maybe(text: str):
    """宽松解析 JSON：原样 / html.unescape 后 / 截取首个 { 或 [。"""
    if not text:
        return None
    for candidate in (text, html_lib.unescape(text).replace("\\/", "/")):
        s = candidate.strip()
        try:
            return json.loads(s)
        except Exception:
            pass
        m = re.search(r"[\[{]", s)
        if m:
            try:
                return json.loads(s[m.start():])
            except Exception:
                pass
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = str(cfg.get("base_url") or "").rstrip("/")
        self.cookies = load_cookies(cfg)
        self.ua = cfg.get("user_agent") or UA_DEFAULT
        self.timeout = int(cfg.get("timeout") or 15)
        self.debug = bool(cfg.get("debug"))
        parts = urllib.parse.urlsplit(self.base)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        ctx = ssl.create_default_context()
        if cfg.get("insecure"):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        # 兼容学校网关的老 TLS 签名算法（OpenSSL 3 默认级别会报 WRONG_SIGNATURE_TYPE）
        try:
            ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
        except ssl.SSLError:
            pass
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx), _NoRedirect()
        )

    def url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        if not path.startswith("/"):
            path = "/" + path
        return self.base + path

    def _absorb(self, headers) -> None:
        try:
            items = headers.get_all("Set-Cookie") or []
        except Exception:
            items = []
        for sc in items:
            first = sc.split(";", 1)[0].strip()
            if "=" in first:
                k, v = first.split("=", 1)
                k = k.strip()
                if v.strip():
                    self.cookies[k] = v.strip()
                else:
                    self.cookies.pop(k, None)

    def _check_session(self, text: str, loc: str = "", status: int = 200) -> None:
        low = (loc + " " + text[:4000]).lower()
        if "errorcode" in low and ("expired" in low or "invalid" in low or "失效" in low):
            raise SessionExpired("会话已失效（并发会话被顶号 / 登录过期），请重新登录后更新 Cookie")
        if "/login" in loc.lower() or "gotologin" in low or "wwopen/sso" in low or "work.weixin.qq.com" in low:
            raise SessionExpired("会话无效或已过期：被重定向到登录页，请重新登录后更新 Cookie")
        if status in (401, 403):
            raise SessionExpired(f"HTTP {status}：会话已失效，请重新登录后更新 Cookie")
        if "请您登录后再使用" in text or "请先登录" in text or 'name="zjh"' in text or "企业微信扫码登录" in text:
            raise SessionExpired("会话无效或已过期（教务提示请登录），请重新登录后更新 Cookie")

    def request(self, method: str, path: str, params: dict | None = None, form: dict | None = None,
                ajax: bool = False, referer: str | None = None) -> str:
        url = self.url(path)
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        data = None
        h = {
            "User-Agent": self.ua,
            "Accept": "application/json, text/javascript, */*; q=0.01" if ajax else "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": referer or self.url(PATH_INDEX),
        }
        if ajax:
            h["X-Requested-With"] = "XMLHttpRequest"
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if form is not None:
            data = urllib.parse.urlencode(form, doseq=True).encode("utf-8")
            h["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            h["Origin"] = self.origin
            h["X-Requested-With"] = "XMLHttpRequest"
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        if self.debug:
            log(f"→ {method} {url}" + (f"\n  form={form}" if form is not None else ""))
        try:
            resp = self.opener.open(req, timeout=self.timeout)
            status, resp_headers, raw = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, resp_headers, raw = e.code, e.headers, e.read()
        except urllib.error.URLError as e:
            raise ApiError(f"网络错误：{e.reason} ({url})") from e
        self._absorb(resp_headers)
        text = decode_bytes(raw)
        if self.debug:
            log(f"← {status} len={len(text)} head={text[:220]!r}")
        loc = resp_headers.get("Location", "") if resp_headers else ""
        if status in (301, 302, 303, 307, 308):
            self._check_session(text, loc=loc, status=302)
            raise ApiError(f"HTTP {status}，被重定向到 {loc}")
        self._check_session(text, loc="", status=status)
        if status >= 400:
            raise ApiError(f"HTTP {status} ({url})")
        return text

    # ---------- 业务接口 ----------

    def get_index_html(self) -> str:
        return self.request("GET", PATH_INDEX)

    def get_result_index_html(self) -> str:
        return self.request("GET", PATH_RESULT_INDEX)

    def get_timetable(self) -> dict:
        page = self.request("GET", PATH_TIMETABLE)
        m = re.search(r"""url:\s*["'](?P<path>/student/courseSelect/thisSemesterCurriculum/[^/"']+/ajaxStudentSchedule/curr/callback)["']""", page)
        if not m:
            m = re.search(r"""["'](/student/[^"']*ajaxStudentSchedule[^"']*callback)["']""", page)
        if not m:
            raise ApiError("无法从课表页解析数据回调接口（页面结构可能已变化，请用 --debug 查看）")
        text = self.request("POST", m.group("path"), ajax=True, referer=self.url(PATH_TIMETABLE))
        data = parse_json_maybe(text)
        if not isinstance(data, dict):
            raise ApiError("课表回调返回不是 JSON：" + text[:200])
        return data

    def get_result_callback(self) -> dict:
        """选课结果页的数据接口（GET，快）：返回下学期已选课程 xkxx / dateList / allUnits。"""
        text = self.request("GET", PATH_RESULT_CALLBACK, ajax=True, referer=self.url(PATH_RESULT_INDEX))
        data = parse_json_maybe(text)
        if not isinstance(data, dict):
            raise ApiError("选课结果数据返回不是 JSON：" + text[:200])
        return data

    def selected_courses(self, timetable: dict | None = None) -> list[dict]:
        """默认查「选课结果」（下学期已选）；传入 timetable 则解析传入数据。"""
        if timetable is not None:
            data = timetable
        else:
            try:
                data = self.get_result_callback()
            except ApiError:
                data = self.get_timetable()
        return parse_selected_courses(data)

    def fetch_course_list(self, category: str, plan: dict | None = None, overrides: dict | None = None):
        """返回 (原始对象列表, 原始 JSON)。"""
        cat = normalize_category(category)
        plan = plan or {}
        params = dict(DEFAULT_LIST_PARAMS[cat])
        if cat == "plan":
            params.update({
                "fajhh": str(plan.get("fajhh") or ""),
                "jhxn": str(plan.get("jhxn") or ""),
                "kcsxdm": str(plan.get("kcsxdm") or ""),
                "xqh": str(plan.get("xqh") or ""),
            })
        if overrides:
            params.update({k: str(v) for k, v in overrides.items()})
        path = f"/student/courseSelect/{CATEGORY_PATH[cat]}/courseList"
        text = self.request("POST", path, form=params, ajax=True)
        data = parse_json_maybe(text)
        if data is None:
            if "选课阶段" in text or "截止" in text:
                raise ApiError("当前不在选课开放阶段（" + text.strip()[:120] + "）")
            raise ApiError("课程列表返回不是 JSON：" + text[:200])
        objs: list[dict] = []
        found_rw = False
        if isinstance(data, dict):
            for k, v in data.items():
                kl = str(k).lower()
                if kl.startswith("rw") and "list" in kl:
                    found_rw = True
                    parsed = v
                    if isinstance(v, str):
                        try:
                            parsed = json.loads(v)
                        except Exception:
                            continue
                    if isinstance(parsed, list):
                        objs.extend(x for x in parsed if isinstance(x, dict))
            if not found_rw:
                cl = data.get("courseList")
                if isinstance(cl, str):
                    try:
                        cl = json.loads(cl)
                    except Exception:
                        cl = []
                if isinstance(cl, list):
                    objs.extend(x for x in cl if isinstance(x, dict))
        elif isinstance(data, list):
            objs = [x for x in data if isinstance(x, dict)]
        return objs, data

    def fetch_rows(self, category: str, plan: dict | None = None) -> list[dict]:
        objs, _ = self.fetch_course_list(category, plan)
        rows = []
        for o in objs:
            row = normalize_course(o)
            if row:
                rows.append(row)
        return rows

    def submit_select(self, deal_type: str, fajhh: str, cand: dict, token: str) -> dict:
        form = {
            "dealType": str(deal_type),
            "kcIds": cand["selId"],
            "kcms": encode_kcms([cand]),
            "fajhh": str(fajhh or ""),
            "sj": "0_0",
            "inputCode": "",
            "tokenValue": token,
        }
        text = self.request("POST", PATH_SUBMIT, form=form, ajax=True)
        data = parse_json_maybe(text)
        if not isinstance(data, dict):
            return {"ok": False, "result": (text or "").strip()[:300], "token": ""}
        return {
            "ok": str(data.get("result", "")) == "ok",
            "result": str(data.get("result") or ""),
            "token": str(data.get("token") or ""),
        }

    def submit_select_full(self, deal_type: str, fajhh: str, cand: dict, token: str) -> dict:
        """真实完整选课流程（2026-12-29 实测）：
        1) checkInputCodeAndSubmit → {"result":"ok","token":...}  只是“校验通过”
        2) POST selectCourses/waitingfor（dealType/kcIds/kcms/fajhh/sj）→ 返回排队页，页面里有 redisKey、kcNum
        3) 轮询 POST selectResult/query（kcNum、redisKey）直到 isFinish，
           result 形如 ["x2.xx5090_01:对不起，您选择的课程已经超过了该课程课组本学期允许修读的最高门数！"]，
           成功文案含「选课成功」。
        返回 {succeeded, result(真实文案), token, kcId}
        """
        form = {
            "dealType": str(deal_type),
            "kcIds": cand["selId"],
            "kcms": encode_kcms([cand]),
            "fajhh": str(fajhh or ""),
            "sj": "0_0",
        }
        first = self.submit_select(deal_type, fajhh, cand, token)
        if not first.get("ok"):
            return {"succeeded": False, "result": first.get("result", ""), "token": first.get("token", ""),
                    "step": "submit"}

        html = self.request("POST", PATH_WAITINGFOR, form=form, referer=self.url(PATH_SUBMIT))
        m_key = re.search(r"""redisKey\s*=\s*["']([^"']+)["']""", html)
        m_num = re.search(r"""kcNum\s*=\s*["']([^"']+)["']""", html)
        if not m_key:
            # 没拿到排队 key：部分学校/场景是同步返回（此时以已选清单复核为准）
            return {"succeeded": True, "result": "ok", "token": first.get("token", ""), "step": "waitingfor-sync"}
        redis_key, kc_num = m_key.group(1), (m_num.group(1) if m_num else "1")

        last_msg = ""
        for _ in range(15):
            txt = self.request("POST", PATH_RESULT_QUERY, form={"kcNum": kc_num, "redisKey": redis_key},
                               ajax=True, referer=self.url(PATH_WAITINGFOR))
            data = parse_json_maybe(txt)
            if isinstance(data, dict) and data.get("isFinish"):
                msgs = [str(x) for x in (data.get("result") or []) if str(x).strip()]
                msg = ""
                for item in msgs:
                    key, _, rest = item.partition(":")
                    if key.strip() == cand.get("kcId"):
                        msg = rest.strip()
                        break
                if not msg and msgs:
                    msg = msgs[0].partition(":")[2].strip() or msgs[0]
                return {"succeeded": ("选课成功" in msg), "result": msg or "(无结果文案)",
                        "token": first.get("token", ""), "step": "query"}
            time.sleep(0.8)
        return {"succeeded": False, "result": last_msg or "选课结果查询超时（队列未返回）",
                "token": first.get("token", ""), "step": "query-timeout"}

    def delete_one(self, fajhh: str, kch: str, kxh: str, token: str) -> str:
        text = self.request("POST", PATH_DELETE, form={
            "fajhh": str(fajhh or ""), "kch": str(kch), "kxh": str(kxh), "tokenValue": token,
        }, ajax=True)
        return text


# ---------- 解析 / 工具 ----------

def extract_token(html: str) -> str:
    """从选课首页提取 tokenValue（兼容 id/name 属性、属性顺序、JS 变量赋值）。"""
    for tag in re.findall(r"<input\b[^>]*>", html, re.I):
        if "tokenValue" in tag:
            vm = re.search(r"""value\s*=\s*["']([^"']*)["']""", tag, re.I)
            if vm and vm.group(1).strip():
                return vm.group(1).strip()
    m = re.search(r"""tokenValue["']?\s*[:=]\s*["']([^"']+)["']""", html)
    if m:
        return m.group(1).strip()
    for pat in (r'name\s*=\s*["\']tokenValue["\'][^>]*value\s*=\s*["\']([^"\']+)["\']',
                r'id\s*=\s*["\']tokenValue["\'][^>]*value\s*=\s*["\']([^"\']+)["\']',
                r'value\s*=\s*["\']([^"\']+)["\'][^>]*(?:name|id)\s*=\s*["\']tokenValue["\']'):
        m = re.search(pat, html, re.I | re.S)
        if m:
            return m.group(1)
    return ""


def is_selection_closed(html: str) -> bool:
    norm = re.sub(r"\s+", "", html_lib.unescape(html)).lower()
    return any(marker in norm for marker in CLOSED_MARKERS)


def extract_open_time(html: str) -> str:
    """教务未开放时页面会显示：对不起，当前选课阶段将在<<2026年12月29日 12:00:00>>开始！"""
    plain = re.sub(r"<[^>]+>", " ", html)
    plain = html_lib.unescape(plain)
    plain = re.sub(r"\s+", " ", plain)
    m = re.search(r"当前选课阶段将在\s*[<《]+\s*([^<>《》]+?)\s*[>》]+\s*开始", plain)
    if m:
        return m.group(1).strip()
    m = re.search(r"当前选课阶段将在\s*([0-9]{4}[^，。！]{0,30}?)\s*开始", plain)
    return m.group(1).strip() if m else ""


class _InputParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.values: dict[str, str] = {}
        self.names: set[str] = set()

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "input":
            return
        d = {k.lower(): (v or "") for k, v in attrs}
        key = d.get("name") or d.get("id")
        if key:
            self.names.add(key)
            if d.get("value") is not None:
                self.values.setdefault(key, d["value"])


def _selected_option_value(html: str, control_id: str) -> str:
    pat = rf"<select[^>]*(?:id|name)=['\"]{re.escape(control_id)}['\"][^>]*>(.*?)</select>"
    m = re.search(pat, html, re.I | re.S)
    if not m:
        return ""
    sel = re.search(r"<option[^>]*value=['\"]([^'\"]*)['\"][^>]*selected[^>]*>", m.group(1), re.I)
    if sel:
        return sel.group(1)
    first = re.search(r"<option[^>]*value=['\"]([^'\"]*)['\"]", m.group(1), re.I)
    return first.group(1) if first else ""


def parse_index(html: str) -> dict:
    p = _InputParser()
    try:
        p.feed(html)
    except Exception:
        pass
    norm = html_lib.unescape(html).replace("\\/", "/")
    raw_paths = sorted({
        m for m in re.findall(r"""["']([^"']*courseSelect[^"']*)["']""", norm)
        if m and not m.startswith(("javascript:", "#"))
    })
    links = [x for x in raw_paths if "index" in x or "fajhh=" in x]
    endpoints = [x for x in raw_paths if x not in links]
    return {
        "inputs": p.values,
        "names": sorted(p.names),
        "links": links,
        "endpoints": endpoints,
        "fajhh": p.values.get("fajhh", ""),
        "jhxn": p.values.get("jhxn", "") or _selected_option_value(html, "jhxn"),
        "kcsxdm": p.values.get("kcsxdm", "") or _selected_option_value(html, "kcsxdm"),
        "xqh": p.values.get("xqh", "") or _selected_option_value(html, "xqh"),
    }


def extract_ctx_value(data, key: str) -> str:
    if isinstance(data, dict):
        v = data.get(key)
        if v is not None and str(v).strip():
            return str(v).strip()
        for nested in data.values():
            found = extract_ctx_value(nested, key)
            if found:
                return found
    elif isinstance(data, list):
        for item in data:
            found = extract_ctx_value(item, key)
            if found:
                return found
    return ""


def parse_selected_courses(timetable: dict) -> list[dict]:
    out: dict[tuple, dict] = {}
    groups = timetable.get("xkxx") if isinstance(timetable, dict) else None
    items = []
    if isinstance(groups, list):
        for g in groups:
            if isinstance(g, dict):
                items.extend(v for v in g.values() if isinstance(v, dict))
            elif isinstance(g, list):
                items.extend(v for v in g if isinstance(v, dict))
    elif isinstance(groups, dict):
        items.extend(v for v in groups.values() if isinstance(v, dict))
    for c in items:
        rid = c.get("id") if isinstance(c.get("id"), dict) else {}
        kch = str(c.get("courseNum") or c.get("courseNumber") or c.get("kch") or c.get("coureNumber")
                  or rid.get("coureNumber") or "").strip()
        kxh = str(c.get("classNum") or c.get("classNumber") or c.get("kxh") or c.get("coureSequenceNumber")
                  or rid.get("coureSequenceNumber") or "").strip()
        kcm = str(c.get("courseName") or c.get("kcm") or "").strip().replace("#@urp001@#", "'")
        if not kch and not kcm:
            continue
        fajhh = str(c.get("fajhh") or c.get("programPlanNumber") or c.get("trainingProgramNumber") or "").strip()
        out.setdefault((kch, kxh, kcm), {
            "kch": kch, "kxh": kxh, "kcm": kcm, "kcId": (f"{kch}_{kxh}" if kch else ""), "fajhh": fajhh,
            "js": str(c.get("attendClassTeacher") or c.get("teacherName") or c.get("skjs") or "").strip(),
            "xf": str(c.get("unit") or c.get("xf") or c.get("credit") or "").strip(),
        })
    return list(out.values())


def _to_int(value):
    s = str(value if value is not None else "").strip()
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    m = re.search(r"-?\d+", s)
    return int(m.group(0)) if m else None


def normalize_course(o: dict) -> dict | None:
    rid = o.get("id") if isinstance(o.get("id"), dict) else {}
    kch = str(o.get("courseNum") or o.get("courseNumber") or o.get("kch") or rid.get("coureNumber") or "").strip()
    kxh = str(o.get("classNum") or o.get("classNumber") or o.get("kxh") or rid.get("coureSequenceNumber") or "").strip()
    term = str(o.get("termCode") or o.get("zxjxjhh") or rid.get("executiveEducationPlanNumber") or "").strip()
    kcm = str(o.get("kcm") or o.get("courseName") or "").strip()
    if not (kch and kxh and kcm):
        return None
    return {
        "kcId": f"{kch}_{kxh}",
        "selId": f"{kch}@{kxh}@{term}",
        "kch": kch, "kxh": kxh, "term": term,
        "kcm": kcm.replace("#@urp001@#", "'"),
        "kcm_raw": kcm,
        "js": str(o.get("skjs") or o.get("teacherName") or "").replace("*", "").strip(),
        "xf": str(o.get("xf") or o.get("unit") or o.get("credit") or "").strip(),
        "left": _to_int(o.get("bkskyl") if o.get("bkskyl") is not None else o.get("remain")),
        "kclb": str(o.get("kclbmc") or o.get("kclbm") or o.get("courseCategoryName") or "").strip(),
        "kcsx": str(o.get("kcsxmc") or o.get("coursePropertyName") or "").strip(),
        "scheme": str(o.get("schemeYear") or "").strip(),
        "raw": o,
    }


def encode_kcms(candidates: list[dict]) -> str:
    """kcms = 逐个字符取 unicode 码点，用逗号连接（系统校验课程名用）。"""
    text = ",".join(f"{c['kcm']}({c['kch']}_{c['kxh']})" for c in candidates)
    return "".join(f"{ord(ch)}," for ch in text)


def classify_submit(res: dict) -> str:
    """返回 ok / already / token / permanent / retry。"""
    if res.get("ok"):
        return "ok"
    r = str(res.get("result") or "").strip()
    rl = r.lower()
    if any(m in rl for m in TOKEN_ERR_MARKERS):
        return "token"
    if any(m in r for m in ALREADY_MARKERS):
        return "already"
    if any(m in r for m in PERM_FAIL_MARKERS):
        return "permanent"
    return "retry"


def classify_message(msg: str, succeeded: bool) -> str:
    """按教务真实结果文案分类：ok / already / token / permanent / retry。"""
    m = (msg or "").strip()
    if succeeded or m == "ok" or "选课成功" in m:
        return "ok"
    ml = m.lower()
    if any(x in ml for x in TOKEN_ERR_MARKERS):
        return "token"
    if any(x in m for x in ALREADY_MARKERS):
        return "already"
    if any(x in m for x in PERM_FAIL_MARKERS):
        return "permanent"
    return "retry"


def describe_target(t: dict) -> str:
    if t.get("kcId"):
        return str(t["kcId"])
    if t.get("kch"):
        cxh = str(t.get("cxh") or "")
        return f"{t['kch']}_{cxh}" if cxh else str(t["kch"])
    return t.get("kcm") or json.dumps(t, ensure_ascii=False)


def target_kc_id(t: dict) -> str:
    if t.get("kcId"):
        return str(t["kcId"]).strip()
    if t.get("kch"):
        cxh = str(t.get("cxh") or "").strip()
        if cxh.isdigit() and len(cxh) == 1:
            cxh = cxh.zfill(2)
        return f"{str(t['kch']).strip()}_{cxh}" if cxh else str(t["kch"]).strip()
    return ""


def match_rows(rows: list[dict], target: dict) -> list[dict]:
    kc_id = str(target.get("kcId") or "").strip()
    kch = str(target.get("kch") or "").strip()
    cxh = str(target.get("cxh") or "").strip()
    kcm = (target.get("kcm") or "").strip()
    if kc_id:
        return [r for r in rows if r["kcId"] == kc_id]
    if kch:
        if cxh.isdigit() and len(cxh) == 1:
            cxh = cxh.zfill(2)
        return [r for r in rows if r["kch"] == kch and (not cxh or r["kxh"] == cxh)]
    if kcm:
        return [r for r in rows if kcm in (r["kcm"] or "")]
    return []


def bootstrap(client: Client) -> dict:
    """读取选课首页 + 课表上下文，得到 token、培养方案号、学年学期等。"""
    html = client.get_index_html()
    token = extract_token(html)
    info = parse_index(html)
    closed = is_selection_closed(html)
    timetable: dict = {}
    try:
        timetable = client.get_timetable()
    except SessionExpired:
        raise
    except ApiError as e:
        log(f"⚠️ 读取课表上下文失败：{e}")
    program_plan = extract_ctx_value(timetable, "programPlanNumber")
    jhxn_cb = extract_ctx_value(timetable, "executiveEducationPlanNumber")
    fajhh = program_plan or info.get("fajhh") or ""
    if not fajhh:
        for link in info.get("links", []):
            m = re.search(r"fajhh=(\d+)", link)
            if m:
                fajhh = m.group(1)
                break
    plan = {
        "fajhh": fajhh,
        "jhxn": info.get("jhxn") or jhxn_cb,
        "kcsxdm": info.get("kcsxdm", ""),
        "xqh": info.get("xqh", ""),
    }
    return {"token": token, "closed": closed, "open_time": extract_open_time(html),
            "info": info, "timetable": timetable, "plan": plan}


def is_action_success(result: str) -> bool:
    r = str(result or "").strip().lower()
    return r == "ok" or any(m in r for m in ("成功", "已提交", "完成", "success"))


def _wait_until(ts: str) -> None:
    ts = (ts or "").strip()
    if not ts:
        return
    target = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S"):
        try:
            target = datetime.strptime(ts, fmt)
            break
        except ValueError:
            continue
    if target is None:
        die(f"start_time 格式错误：{ts}（应为 2026-12-29 12:00:00）")
    last = None
    while True:
        remain = (target - datetime.now()).total_seconds()
        if remain <= 0:
            log("到达开始时间，开始执行")
            return
        if last is None or remain <= 10 or int(remain) // 10 != int(last) // 10:
            log(f"距离开始还有 {int(remain)} 秒…")
        last = remain
        time.sleep(min(remain, 1.0 if remain < 5 else 5.0))


# ---------- probe / list / enrolled ----------

def cmd_probe(args) -> None:
    cfg = load_config(args.config)
    cfg["debug"] = cfg.get("debug") or args.debug
    client = Client(cfg)
    log(f"目标站点：{client.base}")
    log(f"已加载 Cookie {len(client.cookies)} 个：{', '.join(client.cookies.keys()) or '(空)'}")

    # 1) 选课首页
    try:
        html = client.get_index_html()
        token = extract_token(html)
        info = parse_index(html)
        log(f"✅ 选课首页可访问（{len(html)} 字节，title={_title(html)}）")
        if token:
            log(f"   选课已开放：拿到 tokenValue（{token[:6]}…）")
        else:
            ot = extract_open_time(html)
            if ot:
                log(f"   ⏳ 尚未到选课时间：教务提示 {ot} 开始（属正常，「grab」会在开放瞬间自动获取 tokenValue 并提交）")
            elif is_selection_closed(html):
                log("   ⚠️ 页面提示选课阶段已结束/过截止时间")
            else:
                log("   当前拿不到 tokenValue（选课尚未开放或页面结构变化，可用 --debug 查看原始响应）")
        log(f"   页面字段：fajhh={info['fajhh']!r} jhxn={info['jhxn']!r} kcsxdm={info['kcsxdm']!r} xqh={info['xqh']!r}")
        if info["links"]:
            log("   选课链接：")
            for lk in info["links"][:12]:
                log(f"     - {lk}")
        if info["endpoints"]:
            log(f"   其他 courseSelect 接口：{info['endpoints'][:10]}")
    except SessionExpired as e:
        log(f"❌ {e}")
        return
    except ApiError as e:
        log(f"❌ 选课首页：{e}")
        return

    # 2) 课表/上下文 & 已选
    try:
        tt = client.get_timetable()
        sel = parse_selected_courses(tt)
        ctx = {
            "programPlanNumber": extract_ctx_value(tt, "programPlanNumber"),
            "executiveEducationPlanNumber": extract_ctx_value(tt, "executiveEducationPlanNumber"),
            "keys": list(tt.keys())[:12] if isinstance(tt, dict) else str(type(tt)),
        }
        log(f"✅ 课表回调正常：本学期课表 {len(sel)} 门 | 上下文 {ctx}")
        for c in sel[:5]:
            log(f"   {c['kcId']} | {c['kcm']} | 教师={c['js']}")
        try:
            res_sel = client.selected_courses()
            log(f"✅ 选课结果（下学期）已选 {len(res_sel)} 门" + ("：" + "、".join(x["kcm"] for x in res_sel[:10]) if res_sel else ""))
        except ApiError as e:
            log(f"⚠️ 选课结果数据：{e}")
    except SessionExpired as e:
        log(f"❌ {e}")
        return
    except ApiError as e:
        log(f"⚠️ 课表上下文：{e}")

    # 3) 课程列表
    cat = cfg["category"]
    plan = {"fajhh": info["fajhh"], "jhxn": info["jhxn"], "kcsxdm": info["kcsxdm"], "xqh": info["xqh"]}
    try:
        try:
            plan_ctx = bootstrap(client)["plan"]
            plan.update({k: v for k, v in plan_ctx.items() if v})
        except Exception:
            pass
        objs, _ = client.fetch_course_list(cat, plan)
        rows = [r for r in (normalize_course(o) for o in objs) if r]
        log(f"✅ 课程列表（{CATEGORY_LABEL.get(cat, cat)} / {cat}）：{len(objs)} 条原始对象，解析出 {len(rows)} 门"
            f"（fajhh={plan.get('fajhh') or '无'}）")
        for r in rows[:8]:
            log(f"   {r['kcId']} | {r['kcm']} | 教师={r['js']} | 学分={r['xf']} | 课余量={r['left']} | 类别={r['kclb']} | term={r['term']}")
        if objs and not rows:
            log(f"   ⚠️ 原始字段与预期不符，首条对象 keys={list(objs[0].keys())[:25]}")
        if not objs:
            log("   列表为空：可能选课尚未开放/该分类本学期无课，可换 --category 试（可尝试 plan 或 free）")
    except SessionExpired as e:
        log(f"❌ {e}")
    except ApiError as e:
        log(f"❌ 课程列表：{e}")


def _title(html: str) -> str:
    m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
    return m.group(1).strip() if m else "无"


def cmd_list(args) -> None:
    cfg = load_config(args.config)
    cfg["debug"] = cfg.get("debug") or args.debug
    client = Client(cfg)
    boot = bootstrap(client)
    cat = normalize_category(args.category or cfg["category"])
    rows = client.fetch_rows(cat, boot["plan"])
    if args.keyword:
        kw = args.keyword
        rows = [r for r in rows if kw in (r["kcm"] or "") or kw in r["kch"] or kw in r["kcId"]]

    with open("course_list.json", "w", encoding="utf-8") as f:
        json.dump({"category": cat, "plan": boot["plan"], "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "token_available": bool(boot["token"]), "items": rows}, f, ensure_ascii=False, indent=2)
    with open("course_list.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["kcId", "课程号", "课序号", "课程名", "教师", "学分", "课余量", "课程类别", "课程属性", "教学班(termCode)"])
        for r in rows:
            w.writerow([r["kcId"], r["kch"], r["kxh"], r["kcm"], r["js"], r["xf"],
                        "" if r["left"] is None else r["left"], r["kclb"], r["kcsx"], r["term"]])

    log(f"已导出 {len(rows)} 门课程到 course_list.json / course_list.csv（分类 {cat} / {CATEGORY_LABEL.get(cat, '')}）")
    if not rows:
        log("没有课程。可能尚未开放选课或分类不对（可用 --category plan / free / department 再试）")
        return
    log("预览（前 30 条）：")
    for r in rows[:30]:
        log(f"  {r['kcId']} | {r['kcm']} | 教师={r['js']} | 学分={r['xf']} | 课余量={r['left']} | {r['kclb']} {r['kcsx']}")
    log("把要抢的 kcId（课程号_课序号）填进 config.json 的 courses 里即可")


def cmd_enrolled(args) -> None:
    cfg = load_config(args.config)
    cfg["debug"] = cfg.get("debug") or args.debug
    client = Client(cfg)
    rows = client.selected_courses()
    if not rows:
        log("选课结果（下学期）0 门")
        return
    log(f"选课结果（下学期已选）{len(rows)} 门：")
    for r in rows:
        log(f"  {r['kcId'] or '-'} | {r['kcm']} | 教师={r['js']}")


def _matches_selected(rows: list[dict], cand: dict) -> bool:
    """cand 是否出现在已选清单里：优先按 kch+kxh，其次按课程名。"""
    for x in rows:
        if x.get("kch") and cand.get("kch") and x["kch"] == cand["kch"] and (not x.get("kxh") or x["kxh"] == cand["kxh"]):
            return True
        xk, ck = (x.get("kcm") or "").strip(), (cand.get("kcm") or "").strip()
        if xk and ck and (xk == ck or ck in xk or xk in ck):
            return True
    return False


# ---------- grab / wait ----------

def _select_loop(cfg: dict, wait_mode: bool) -> None:
    client = Client(cfg)
    boot = bootstrap(client)
    token = boot["token"]
    sel = parse_selected_courses(boot["timetable"])
    log(f"培养方案 fajhh={boot['plan'].get('fajhh') or '未知'}；本学期课表 {len(sel)} 门")
    done: list[dict] = []
    try:
        done = client.selected_courses()
        log(f"选课结果（下学期）已选 {len(done)} 门" + ("：" + "、".join(x["kcm"] for x in done[:10]) if done else ""))
    except ApiError as e:
        log(f"⚠️ 读取选课结果失败：{e}")
    if token:
        log("选课已开放（已拿到 tokenValue）")
    elif boot.get("open_time"):
        log(f"⏳ 选课尚未开放：教务提示 {boot['open_time']} 开始，脚本会轮询到开放瞬间自动获取 tokenValue 并提交")
    else:
        log("⚠️ 选课首页暂未返回 tokenValue（选课尚未开放或已截止），脚本会轮询等待开放")
    if boot["closed"]:
        log("⚠️ 首页提示：当前选课阶段已结束/过截止时间")

    targets = [t for t in (cfg.get("courses") or []) if (t.get("action") or "select") == "select"]
    if not targets:
        die("config.courses 里没有要选的课程（action 为 select 或省略）")

    if wait_mode:
        interval = max(float((cfg.get("wait") or {}).get("interval_sec") or 3), 1.0)
    else:
        _wait_until(cfg.get("start_time", ""))
        interval = max(int(cfg.get("interval_ms") or 300), 100) / 1000.0

    pending = []
    for t in targets:
        item = dict(t)
        item.update({"_cat": normalize_category(t.get("category") or cfg["category"]),
                     "_resolved": None, "_attempts": 0, "_last_msg": "", "_last_log": 0.0})
        pending.append(item)

    if done:
        kept = []
        for item in pending:
            already = any(
                (item.get("kcId") and item["kcId"] == x.get("kcId"))
                or (item.get("kcm") and item["kcm"] in (x.get("kcm") or ""))
                for x in done
            )
            if already:
                log(f"✅ 已在选课结果中，跳过：{describe_target(item)}")
            else:
                kept.append(item)
        pending = kept
    if not pending:
        log("所有目标都已在选课结果中，无需再抢（去「选课结果」页面确认即可）")
        return

    mode = "蹲课" if wait_mode else "抢课"
    log(f"开始{mode}：{len(pending)} 个目标，间隔 {interval:g}s，Ctrl+C 停止")

    def status(item: dict, msg: str) -> None:
        now = time.time()
        if msg != item["_last_msg"] or now - item["_last_log"] >= 5:
            log(f"… {describe_target(item)}：{msg}")
            item["_last_msg"], item["_last_log"] = msg, now

    try:
        while pending:
            # token 缺失时每轮尝试从首页拿（选课一开放立刻拿到）
            if not token:
                try:
                    html = client.get_index_html()
                    new_token = extract_token(html)
                    info = parse_index(html)
                    ot = extract_open_time(html)
                    if ot:
                        boot["open_time"] = ot
                    if info.get("fajhh"):
                        boot["plan"]["fajhh"] = info["fajhh"]
                    for key in ("jhxn", "kcsxdm", "xqh"):
                        if info.get(key):
                            boot["plan"][key] = info[key]
                    if new_token:
                        token = new_token
                        log("✅ 检测到选课开放（拿到 tokenValue），开始提交")
                except SessionExpired:
                    raise
                except ApiError as e:
                    log(f"获取选课首页失败：{e}")

            # 只给“还没锁定”的分类拉课程列表；锁定后直接提交，省去每轮拉列表的时间
            need_cats = sorted({t["_cat"] for t in pending if t["_resolved"] is None})
            rows_by_cat: dict[str, list[dict]] = {}
            for cat in need_cats:
                try:
                    rows_by_cat[cat] = client.fetch_rows(cat, boot["plan"])
                except SessionExpired:
                    raise
                except ApiError as e:
                    log(f"获取课程列表失败（{CATEGORY_LABEL.get(cat, cat)}）：{e}")

            for item in list(pending):
                cat = item["_cat"]
                if item["_resolved"] is None:
                    rows = rows_by_cat.get(cat)
                    if rows is None:
                        continue
                    matches = match_rows(rows, item)
                    if not matches:
                        status(item, "未在课程列表中找到（可能还没放课/已满被隐藏/课程号不对）")
                        continue
                    if len(matches) > 1:
                        log(f"⚠️ 目标 {describe_target(item)} 匹配到 {len(matches)} 个教学班，请改用 kcId（课程号_课序号）精确指定：")
                        for r in matches[:20]:
                            log(f"   {r['kcId']} | {r['kcm']} | 教师={r['js']} | 课余量={r['left']}")
                        pending.remove(item)
                        continue
                    rs = matches[0]
                    item["_resolved"] = {"kcId": rs["kcId"], "selId": rs["selId"], "kch": rs["kch"],
                                         "kxh": rs["kxh"], "kcm": rs["kcm"]}
                    log(f"目标锁定：{rs['kcId']} | {rs['kcm']} | 教师={rs['js']} | 学分={rs['xf']} | 课余量={rs['left']} | 类别={rs['kclb']}")

                cand = item["_resolved"]
                if not token:
                    status(item, f"选课尚未开放（教务提示 {boot.get('open_time') or '开始时间见通知'} 开始），到点自动提交")
                    continue

                item["_attempts"] += 1
                log(f"⚡ 提交选课：{cand['kcId']} | {cand['kcm']}（第 {item['_attempts']} 次）")
                try:
                    res = client.submit_select_full(CATEGORY_DEAL_TYPE[cat], boot["plan"].get("fajhh", ""), cand, token)
                except SessionExpired:
                    raise
                except TokenError:
                    token = ""
                    continue
                except ApiError as e:
                    status(item, f"提交异常：{e}")
                    continue
                if res.get("token"):
                    token = res["token"]

                result_msg = str(res.get("result") or "")
                kind = classify_message(result_msg, bool(res.get("succeeded")))
                if kind in ("ok", "already"):
                    verified = True
                    if kind == "ok" and cfg.get("verify_after_select", True):
                        try:
                            got = client.selected_courses()
                            verified = _matches_selected(got, cand)
                            log(f"   教务回复：{result_msg}；复核选课结果：{'✅ 已在结果中' if verified else '❌ 未找到'}"
                                f"（下学期已选 {len(got)} 门：{'、'.join(x['kcm'] for x in got[:5]) or '无'}）")
                        except ApiError as e:
                            log(f"   教务回复：{result_msg}；复核失败：{e}")
                    if verified:
                        log(f"🎉 {mode}成功：{cand['kcId']} {cand['kcm']}（选课结果已复核）")
                        pending.remove(item)
                        if cfg.get("one_of") and pending:
                            log(f"one_of（任一即可）：已成功 1 门，取消剩余 {len(pending)} 个目标（每人每学期只能选 1 门公选课）")
                            pending.clear()
                        break
                    status(item, "教务提示成功但复核未找到，继续尝试")
                elif kind == "token":
                    log(f"token 失效（{result_msg}），重新获取选课首页 token…")
                    token = ""
                    try:
                        token = extract_token(client.get_index_html())
                    except ApiError:
                        pass
                elif kind == "permanent":
                    log(f"❌ 硬性失败，停止该目标：{result_msg}")
                    pending.remove(item)
                else:
                    status(item, f"未成功：{result_msg or '(空)'}")
            if pending:
                time.sleep(interval)
    except KeyboardInterrupt:
        log("已手动停止")
    if not pending:
        log(f"全部目标已完成（{mode}结束）")


def cmd_grab(args) -> None:
    cfg = load_config(args.config)
    cfg["debug"] = cfg.get("debug") or args.debug
    if getattr(args, "category", None):
        cfg["category"] = normalize_category(args.category)
    _select_loop(cfg, wait_mode=False)


def cmd_wait(args) -> None:
    cfg = load_config(args.config)
    cfg["debug"] = cfg.get("debug") or args.debug
    if getattr(args, "category", None):
        cfg["category"] = normalize_category(args.category)
    _select_loop(cfg, wait_mode=True)


# ---------- drop ----------

def cmd_drop(args) -> None:
    cfg = load_config(args.config)
    cfg["debug"] = cfg.get("debug") or args.debug
    client = Client(cfg)
    boot = bootstrap(client)
    token = boot["token"]
    if not token:
        die("选课首页没有 tokenValue（当前未开放选课或已过截止时间），无法退课")
    targets = [t for t in (cfg.get("courses") or []) if (t.get("action") or "") == "drop"]
    if not targets:
        die("config.courses 里没有 action 为 drop 的课程")

    sel = parse_selected_courses(boot["timetable"])
    for t in targets:
        kc = target_kc_id(t)
        hits = []
        if "_" in kc:
            kch, kxh = kc.split("_", 1)
            hits = [x for x in sel if x["kch"] == kch and x["kxh"] == kxh]
        elif kc:
            hits = [x for x in sel if x["kch"] == kc]
        if not hits and t.get("kcm"):
            hits = [x for x in sel if t["kcm"] in (x["kcm"] or "")]
        if not hits:
            log(f"❌ 未在已选课程中找到退课目标：{describe_target(t)}")
            continue
        if len(hits) > 1:
            log(f"❌ 退课目标 {kc} 匹配到多门已选课程，请用 kcId 精确指定：")
            for x in hits:
                log(f"   {x['kcId']} | {x['kcm']}")
            continue
        hit = hits[0]
        fajhh = hit.get("fajhh") or boot["plan"].get("fajhh", "")
        log(f"⚡ 提交退课：{hit['kcId']} {hit['kcm']}（fajhh={fajhh or '空'}）")
        try:
            text = client.delete_one(fajhh, hit["kch"], hit["kxh"], token)
        except SessionExpired as e:
            die(str(e))
        except ApiError as e:
            log(f"❌ 退课提交异常：{e}")
            continue
        if is_action_success(text):
            try:
                still = any(x["kcId"] == hit["kcId"] for x in client.selected_courses())
            except ApiError:
                still = None
            if still:
                log(f"⚠️ 教务提示：{text.strip()[:80]}，但复核仍在已选清单里，请手动到选课结果页确认")
            else:
                log(f"✅ 退课成功：{hit['kcId']} {hit['kcm']}")
        else:
            log(f"❌ 退课未成功：{(text or '').strip()[:200]}")


# ---------- 入口 ----------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", "-c", default="config.json", help="配置文件路径（默认 config.json）")
    common.add_argument("--debug", action="store_true", help="打印请求/响应调试信息")

    ap = argparse.ArgumentParser(
        prog="main.py",
        description="北邮世纪学院教务系统（URP 新版 /student/courseSelect）抢课/蹲课/退课 工具",
        parents=[common],
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe", parents=[common], help="检查 Cookie、选课首页 token、分类与课程列表")
    p_list = sub.add_parser("list", parents=[common], help="导出课程列表（CSV/JSON）")
    p_list.add_argument("--category", default="", help="school 校任选(默认) / plan 方案 / department 系任选 / free 自由选课")
    p_list.add_argument("--keyword", "-k", default="", help="按课程名 / 课程号 / kcId 过滤")
    for name, help_text in (("grab", "定时抢课（token 自动获取/刷新，轮询名额并提交）"),
                            ("wait", "蹲课（大间隔查名额并提交）")):
        p = sub.add_parser(name, parents=[common], help=help_text)
        p.add_argument("--category", default="", help="临时覆盖 config.category")
    sub.add_parser("enrolled", parents=[common], help="查看已选课程")
    sub.add_parser("drop", parents=[common], help="退课（courses 中 action=drop 的项）")
    return ap


def main(argv=None) -> None:
    args = build_parser().parse_args(argv)
    handlers = {"probe": cmd_probe, "list": cmd_list, "grab": cmd_grab, "wait": cmd_wait,
                "enrolled": cmd_enrolled, "drop": cmd_drop}
    try:
        handlers[args.cmd](args)
    except SessionExpired as e:
        die(str(e))
    except TokenError as e:
        die(str(e))
    except ApiError as e:
        log(f"❌ {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        log("已手动停止")
        sys.exit(130)


if __name__ == "__main__":
    main()
