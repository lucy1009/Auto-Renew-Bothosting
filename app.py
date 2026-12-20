#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os, re, sys, time, random, requests, subprocess,ctypes
from seleniumbase import SB

# 环境变量配置(可以直接私库在双引号里填写)
COOKIE        = os.environ.get("COOKIE") or ""           # 可选: 登录 Cookie 串, 有则优先用它跳过登录
EMAIL         = os.environ.get("EMAIL") or ""           # 邮箱必填，登录和通知使用
PASSWORD      = os.environ.get("PASSWORD") or ""        # 主用密码登录方式, 失败时才使用,必须填写
TG_CHAT_ID    = os.environ.get("TG_CHAT_ID") or ""      # TG chat id,不填写不通知，需和bot token一起填写生效
TG_BOT_TOKEN  = os.environ.get("TG_BOT_TOKEN") or ""    # TG bot token 

BASE_URL = "https://bot-hosting.net"

if not (EMAIL and PASSWORD):
    print("ℹ️ 未配置 EMAIL 和 PASSWORD,脚本终止。")
    sys.exit(1)

# 发送tg通知
def send_telegram_message(message: str):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("⚠️ Telegram 未配置，跳过通知")
        return
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TG_CHAT_ID, "text": message}, timeout=10)
        print("✅ Telegram 通知已发送")
    except Exception as e:
        print(f"❌ Telegram 发送失败: {e}")

# 通知格式
def format_notification(status: str, extra: str = "", error: str = "", expiry_date: str = "") -> str:
    local_time = time.gmtime(time.time() + 8 * 3600)
    now = time.strftime("%Y-%m-%d %H:%M:%S", local_time)
    if '@' in EMAIL:
        name, domain = EMAIL.split('@', 1)
        if len(name) > 4:
            masked_email = f"{name[:2]}****{name[-2:]}@{domain}"
        else:
            masked_email = f"{name}@{domain}"
    else:
        masked_email = EMAIL[:2] + '****' 
    
    lines = [
        "🇫🇮 Bot-hosting 续期通知",
        "",
        f"{status}",
        f"👤 登录账户: {masked_email}",
    ]
    if expiry_date:
        lines.append(f"📅 到期时间: {expiry_date}")
    if extra:
        lines.append(extra)
    if error:
        lines.append(f"⚠️ 错误信息: {error}")
    lines.append(f"⏱️ 登录时间: {now}")
    return "\n".join(lines)

# ---------- 基础工具 ----------
def js(sb, script, default=None, errors=None):
    try:
        result = sb.execute_script(script)
        return default if result is None else result
    except Exception as e:
        if errors is not None:
            errors.append(f"execute_script: {type(e).__name__}: {e}")
        try:
            result = sb.cdp.evaluate("(function(){ " + script + " })()")
            return default if result is None else result
        except Exception as e2:
            if errors is not None:
                errors.append(f"cdp.evaluate: {type(e2).__name__}: {e2}")
            return default

# Turnstile 定位失败时的现场诊断快照
def diag_turnstile_dom(sb, errors=None):
    snap = js(sb, """
        var out = [];
        var ifr = document.querySelectorAll('iframe');
        out.push('top-doc iframes: ' + ifr.length);
        for (var i = 0; i < ifr.length; i++) {
            var r = ifr[i].getBoundingClientRect();
            out.push('iframe w=' + Math.round(r.width) + ' h=' + Math.round(r.height) + ' src=' + (ifr[i].src || '').slice(0, 90));
        }
        var ts = document.querySelectorAll('[class*="turnstile"], [id*="turnstile"], input[name="cf-turnstile-response"]');
        out.push('turnstile-ish elements: ' + ts.length);
        for (var j = 0; j < ts.length; j++) {
            var rr = ts[j].getBoundingClientRect();
            var cls = (typeof ts[j].className === 'string') ? ts[j].className : (ts[j].getAttribute('class') || '');
            out.push(' - ' + ts[j].tagName + ' class=' + cls + ' w=' + Math.round(rr.width) + ' h=' + Math.round(rr.height));
        }
        out.push('window.turnstile=' + (typeof window.turnstile) + ' readyState=' + document.readyState);
        return out.join('\\n');
    """, "")
    for line in str(snap).splitlines():
        print("   [diag] " + line)
    if errors:
        for err in errors:
            print("   [diag][exec-error] " + str(err)[:200])

#  页面注入脚本
# Turnstile token（官方 JS 接口 或 表单隐藏域），未通过时为空串
TURNSTILE_TOKEN_JS = """
try { if (window.turnstile && window.turnstile.getResponse) {
        var t = window.turnstile.getResponse(); if (t) return t; } } catch (e) {}
var el = document.querySelector('input[name="cf-turnstile-response"]');
return el ? (el.value || '') : '';
"""

TURNSTILE_EXISTS_JS = """
return document.querySelector(
    'input[name="cf-turnstile-response"], iframe[src*="challenges.cloudflare.com"], .cf-turnstile'
) !== null;
"""
TS_COORDS_JS = """
function findWidget(root) {
    var els = root.querySelectorAll(
        'iframe[src*="challenges.cloudflare.com"], .cf-turnstile, [id*="cf-chl"]');
    for (var i = 0; i < els.length; i++) {
        var r = els[i].getBoundingClientRect();
        if (r.width > 50 && r.height > 20) return els[i];
    }
    var all = root.querySelectorAll('*');
    for (var j = 0; j < all.length; j++) {
        if (all[j].shadowRoot) {
            var f = findWidget(all[j].shadowRoot);
            if (f) return f;
        }
    }
    return null;
}
function boxFromTokenInput() {
    var el = document.querySelector('input[name="cf-turnstile-response"]');
    var cur = el ? el.parentElement : null;
    for (var k = 0; k < 6 && cur; k++) {
        var r = cur.getBoundingClientRect();
        if (r.width > 100 && r.width < 600 && r.height > 30 && r.height < 140) return cur;
        cur = cur.parentElement;
    }
    return null;
}
var hit = findWidget(document) || boxFromTokenInput();
if (!hit) return null;
var hr = hit.getBoundingClientRect();
return {cx: Math.round(hr.x + 30), cy: Math.round(hr.y + hr.height / 2)};
"""

# Turnstile 脚本异步渲染，轮询等待组件出现
def wait_turnstile_present(sb, timeout=12):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if js(sb, TURNSTILE_EXISTS_JS, False):
            return True
        time.sleep(1)
    return False

def _activate_window():
    if os.name == "nt":
        return

    for cls in ["chrome", "chromium", "Chromium", "Chrome", "google-chrome"]:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls], capture_output=True, text=True, timeout=3)
            wids = [w for w in r.stdout.strip().split("\n") if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[0]], timeout=3, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                return
        except Exception:
            pass
    try:
        subprocess.run(["xdotool", "getactivewindow", "windowactivate"], timeout=3, stderr=subprocess.DEVNULL)
    except Exception:
        pass

def _windows_mouse_click(x: int, y: int):
    try:
        user32 = ctypes.windll.user32
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.08)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.03)
        user32.mouse_event(0x0004, 0, 0, 0, 0)
    except Exception:
        pass

def _xdotool_click(x: int, y: int):
    if os.name == "nt":
        _windows_mouse_click(x, y)
        return

    _activate_window()
    try:
        subprocess.run(["xdotool", "mousemove", "--sync", str(x), str(y)], timeout=3, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        subprocess.run(["xdotool", "click", "1"], timeout=2, stderr=subprocess.DEVNULL)
    except Exception:
        os.system(f"xdotool mousemove {x} {y} click 1 2>/dev/null")

def turnstile_token(sb) -> str:
    token = js(sb, TURNSTILE_TOKEN_JS, "")
    return token if isinstance(token, str) else ""

def _click_turnstile(sb, locate_timeout=10) -> bool:
    coords = None
    errors = []
    deadline = time.time() + locate_timeout
    while time.time() < deadline:
        coords = js(sb, TS_COORDS_JS, None, errors)
        if coords:
            break
        time.sleep(1)
    if not coords:
        print("⚠️ 无法定位 Turnstile 坐标, 打印现场诊断:")
        diag_turnstile_dom(sb, errors)
        return False

    try:
        wi = js(sb, "return '' + (window.screenX || 0) + '|' + (window.screenY || 0) + '|' +"
                    " window.outerHeight + '|' + window.innerHeight;", "")
        parts = str(wi).split("|")
        sx, sy = int(parts[0] or 0), int(parts[1] or 0)
        bar = int(parts[2] or 800) - int(parts[3] or 768)
        ax = int(coords["cx"]) + sx
        ay = int(coords["cy"]) + sy + bar
        print(f"🖱️ 底层点击 Turnstile ({ax}, {ay})")
        _xdotool_click(ax, ay)
        time.sleep(3)
        return True
    except Exception as e:
        print(f"⚠️ 底层点击失败: {e}")
        return False

def click_turnstile(sb) -> bool:
    if _click_turnstile(sb):
        return True
    coords = js(sb, TS_COORDS_JS)
    if coords:
        try:
            if hasattr(sb, "cdp") and hasattr(sb.cdp, "gui_click_x_y"):
                print(f"🖱️ 坐标点击 Turnstile ({coords['cx']},{coords['cy']})")
                sb.cdp.gui_click_x_y(int(coords["cx"]), int(coords["cy"]))
                return True
        except Exception as e:
            print(f"⚠️ 坐标点击失败: {e}")
    try:
        if hasattr(sb, "cdp") and hasattr(sb.cdp, "click_captcha"):
            print("🖱️ 兜底调用cdp点击 ...")
            sb.cdp.click_captcha()
            return True
        print("⚠️ 当前 SeleniumBase 版本无 sb.cdp.click_captcha")
    except Exception as e:
        print(f"⚠️ click_captcha 出错: {e}")
    return False

def solve_turnstile(sb, timeout=75, tag="Turnstile", first_wait=15, max_clicks=2) -> bool:
    if turnstile_token(sb):
        return True

    deadline = time.time() + timeout
    next_click = time.time() + first_wait
    clicks = 0
    while time.time() < deadline:
        if turnstile_token(sb):
            print(f"✅ {tag}已通过(已获取 token)")
            return True
        if time.time() >= next_click and clicks < max_clicks:
            clicks += 1
            print(f"🖱️ 第 {clicks} 次点击 Turnstile 验证框...")
            click_turnstile(sb)
            next_click = time.time() + 20 + random.uniform(0, 5)
        time.sleep(2)
    ok = bool(turnstile_token(sb))
    print(f"{'✅' if ok else '❌'} {tag}{'已通过' if ok else '未通过'}")
    return ok

def handle_turnstile(sb) -> bool:
    print("🛡️ 处理 Turnstile 验证...")
    return solve_turnstile(sb, timeout=75, tag="Turnstile", first_wait=15, max_clicks=2)
    

def parse_cookies(raw: str):
    """支持两种格式: 'name=value; name2=value2' 或 JSON 数组 [{name,value,domain,path}]"""
    raw = (raw or "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            items = json.loads(raw)
            return [c for c in items if isinstance(c, dict) and c.get("name") and c.get("value")]
        except Exception:
            return []
    cookies = []
    for part in raw.split(";"):
        part = part.strip()
        if "=" in part:
            name, value = part.split("=", 1)
            cookies.append({"name": name.strip(), "value": value.strip()})
    return cookies

def try_cookie_login(sb) -> bool:
    """注入 COOKIE 后直达账单页, 成功返回 True"""
    cookies = parse_cookies(COOKIE)
    if not cookies:
        print("ℹ️ 未配置 COOKIE, 走账号密码登录")
        return False
    print(f"🍪 检测到 COOKIE ({len(cookies)} 个), 尝试 Cookie 登录...")
    try:
        sb.open(BASE_URL)
        sb.wait_for_ready_state_complete()
        for c in cookies:
            cookie = {"name": c["name"], "value": c["value"],
                      "domain": c.get("domain") or "bot-hosting.net",
                      "path": c.get("path") or "/", "secure": True}
            try:
                sb.driver.add_cookie(cookie)
            except Exception as e:
                print(f"⚠️ Cookie {c['name']} 注入失败: {str(e)[:80]}")
        sb.open(f"{BASE_URL}/dash/billings")
        sb.wait_for_ready_state_complete()
        sb.sleep(3)
        url = sb.get_current_url()
        print(f"📝 Cookie 登录后URL: {url}, Title: {sb.get_title()}")
        if "/dash/billings" in url and "/login" not in url and "error=" not in url:
            print("✅ Cookie 登录成功, 已到达账单页")
            return True
        print("❌ Cookie 已失效或不完整, 回退账号密码登录")
        return False
    except Exception as e:
        print(f"❌ Cookie 登录异常: {type(e).__name__}: {str(e)[:120]}, 回退账号密码登录")
        return False

# 获取当前出口ip
def get_current_ip(proxy_server: str = "") -> str:
    proxies = None
    if proxy_server:
        proxies = {"http": proxy_server, "https": proxy_server}
    response = requests.get("https://api.ip.sb/ip", proxies=proxies, timeout=15)
    response.raise_for_status()
    return response.text.strip()

# 时间格式化
def format_countdown(countdown_str: str) -> str:
    try:
        h, m, _ = countdown_str.split(':')
        h = int(h)
        m = int(m)
        if h > 0:
            return f"{h}h{m}min"
        else:
            return f"{m}min"
    except:
        return countdown_str

# 归一化日期为 YYYY/MM/DD (支持中英文界面)
_MONTHS = {m: i + 1 for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
def normalize_date(date_str: str) -> str:
    s = date_str.strip()
    m = re.match(r'(\d{4})年(\d{1,2})月(\d{1,2})日', s)
    if m:
        return f"{m.group(1)}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"
    m = re.match(r'(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})', s)
    if m:
        return f"{m.group(1)}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"
    m = re.match(r'(\d{1,2})/(\d{1,2})/(\d{4})', s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), m.group(3)
        # a>12 只能是 DD/MM/YYYY; b>12 只能是 MM/DD/YYYY; 都 <=12 时按 MM/DD/YYYY
        month, day = (b, a) if a > 12 else (a, b)
        return f"{y}/{month:02d}/{day:02d}"
    m = re.match(r'(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(\d{4})', s)
    if m and m.group(2)[:3].lower() in _MONTHS:
        return f"{m.group(3)}/{_MONTHS[m.group(2)[:3].lower()]:02d}/{int(m.group(1)):02d}"
    m = re.match(r'([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})', s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        return f"{m.group(3)}/{_MONTHS[m.group(1)[:3].lower()]:02d}/{int(m.group(2)):02d}"
    return s

DATE_RE = (r"(\d{4}年\d{1,2}月\d{1,2}日"
           r"|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
           r"|\d{1,2}/\d{1,2}/\d{4}"
           r"|\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4}"
           r"|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4})")

# 冷却倒计时 (中英文): "Renewal cooldown 23:59:59" / "20:52:01 后可续期" 等 (时间可在关键词前或后)
COOLDOWN_RE = (r"(?:(?:Renewal cooldown|Renew in|续期冷却|冷却中|可续期倒计时)"
               r"[^\d]{0,20}(\d{1,2}:\d{2}:\d{2})"
               r"|(\d{1,2}:\d{2}:\d{2})\s*(?:后可续期|后可再次续期|until renewal))")

# 获取过期日期 (中英文界面)
def extract_expiry_date(page_source: str) -> str:
    patterns = [
        # 优先匹配带关键词的: Expires / 到期 / 有效期至 等
        r"(?:Expires?|Expiry|Renewal date|到期(?:时间|日期)?|过期(?:时间|日期)?"
        r"|续期日期|有效期至?|截止(?:时间|日期)?)\s*[:：\-]?\s*" + DATE_RE,
        DATE_RE,                                # 兜底匹配任意日期
    ]
    for pattern in patterns:
        match = re.search(pattern, page_source, re.I)
        if match:
            return normalize_date(match.group(1))
    # 相对时间: "Expires in 3 days" / "还有3天到期" / "3天后到期"
    rel = (re.search(r"Expires?\s+in\s+(\d+)\s*days?", page_source, re.I)
           or re.search(r"(?:还有|剩余)\s*(\d+)\s*天[^\n]{0,6}(?:到期|过期)", page_source)
           or re.search(r"(\d+)\s*天后(?:到期|过期)", page_source))
    if rel:
        target = time.gmtime(time.time() + 8 * 3600 + int(rel.group(1)) * 86400)
        return time.strftime("%Y/%m/%d", target)
    return None

# 从 DOM 的所有 st-meta 元素提取到期日期 (不只看第一个)
def get_expiry_from_dom(sb) -> str:
    texts = js(sb, """
        var els = document.querySelectorAll('span.st-meta, .st-meta, [class*="st-meta"]');
        var out = [];
        for (var i = 0; i < els.length; i++) out.push(els[i].innerText || els[i].textContent || '');
        return out;
    """, [])
    if isinstance(texts, list):
        for t in texts:
            match = re.search(DATE_RE, str(t))
            if match:
                return normalize_date(match.group(1))
    return None

def page_text(sb) -> str:
    try:
        return sb.get_page_text() + "\n" + sb.get_page_source()
    except Exception:
        try:
            return sb.get_page_source()
        except Exception:
            return ""

# 等账单页套餐栏真正渲染出来, 而不是固定 sleep
_BILLING_KEYWORDS = ("Renew", "续期", "Expires", "到期", "No renewal",
                     "无需续期", "没有机器人", "暂无部署", "Free plan", "免费套餐")
def wait_billing_content(sb, timeout=20) -> str:
    deadline = time.time() + timeout
    text = ""
    while time.time() < deadline:
        text = page_text(sb)
        if any(k in text for k in _BILLING_KEYWORDS):
            # 再等 2 秒让套餐栏数据填完
            sb.sleep(2)
            return page_text(sb)
        sb.sleep(1)
    return text

# 枚举页面上可见按钮的文字 (中英文界面通用, 不依赖具体文案选择器)
_BUTTONS_JS = """
var root = document;
var scope = %SCOPE%;
if (scope) { var d = document.querySelector(scope); if (d) root = d; }
var els = root.querySelectorAll('button, a, [role="button"]');
var out = [];
for (var i = 0; i < els.length; i++) {
    var r = els[i].getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    out.push((els[i].innerText || els[i].textContent || '').trim().replace(/\\s+/g, ' '));
}
return out;
"""
def list_buttons(sb, scope=""):
    texts = js(sb, _BUTTONS_JS.replace("%SCOPE%", repr(scope) if scope else "''"), [])
    return [str(t) for t in texts] if isinstance(texts, list) else []

def mark_button(sb, index, marker, scope=""):
    script = """
var root = document;
var scope = %SCOPE%;
if (scope) { var d = document.querySelector(scope); if (d) root = d; }
var els = root.querySelectorAll('button, a, [role="button"]');
var visible = [];
for (var i = 0; i < els.length; i++) {
    var r = els[i].getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    visible.push(els[i]);
}
if (%INDEX% >= visible.length) return false;
visible[%INDEX%].id = %MARKER%;
visible[%INDEX%].scrollIntoView({block: 'center'});
return true;
""".replace("%SCOPE%", repr(scope) if scope else "''") \
   .replace("%INDEX%", str(index)).replace("%MARKER%", repr(marker))
    return bool(js(sb, script, False))

_RENEW_TEXT_RE = re.compile(
    r"Renew free plan|Renew for 4 days|Renew now"
    r"|续期免费|免费套餐续期|立即续期|续期\s*4\s*天|确认续期", re.I)

# 返回 (kind, countdown, button_text, selector); kind: 'renew' / 'cooldown' / None
def find_renew_state(sb, text=""):
    buttons = list_buttons(sb)
    for i, btn in enumerate(buttons):
        m = re.search(COOLDOWN_RE, btn, re.I)
        if m:
            return ("cooldown", m.group(1) or m.group(2), btn, None)
    # 倒计时也可能不在按钮上, 在页面文本里兜底找一次
    m = re.search(COOLDOWN_RE, text or page_text(sb), re.I)
    if m:
        return ("cooldown", m.group(1) or m.group(2), "", None)
    for i, btn in enumerate(buttons):
        if _RENEW_TEXT_RE.search(btn) or btn.strip() in ("续期", "Renew"):
            if mark_button(sb, i, "__renew_btn__"):
                return ("renew", None, btn, "#__renew_btn__")
    return (None, None, "", None)

_MODAL_RENEW_RE = re.compile(
    r"Renew for 4 days|续期\s*4\s*天|确认续期|立即续期|延长\s*4\s*天", re.I)

def find_modal_renew_button(sb):
    # 先在弹窗里找, 再退到全页; 优先认"续期4天/确认续期"这类确认文案,
    # 避免误点外层"续期免费套餐"按钮
    for scope in ('div[role="dialog"]', ""):
        buttons = list_buttons(sb, scope)
        for pattern in (_MODAL_RENEW_RE, None):
            for i, btn in enumerate(buttons):
                if pattern is not None:
                    hit = bool(pattern.search(btn))
                else:
                    hit = btn.strip() in ("续期", "Renew", "确认", "Confirm")
                if hit and mark_button(sb, i, "__modal_renew_btn__", scope):
                    return "#__modal_renew_btn__", btn
    return None, ""

def is_no_deployment(text: str) -> bool:
    return any(k in text for k in (
        "No renewal needed", "no bots", "无需续期", "没有机器人",
        "暂无部署", "没有部署", "部署后", "starts when you deploy"))

def log_buttons(sb):
    buttons = [b for b in list_buttons(sb) if b]
    print(f"🔍 页面按钮({len(buttons)}): " + " | ".join(buttons[:30])[:500])

# 主流程
def main():
    print("#" * 25)
    print("   Bot-hosting 自动续期")
    print("#" * 25)

    IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
    PROXY_SERVER = os.environ.get("PROXY_SERVER", "").strip() or "http://127.0.0.1:1080"
    HEADLESS = os.environ.get("HEADLESS", "false").lower() == "true" 

    sb_kwargs = {"uc": True, "headless": HEADLESS, "locale_code": "en-US"}

    if IS_PROXY:
        print(f"🔗 挂载代理: {PROXY_SERVER}")
        sb_kwargs["proxy"] = PROXY_SERVER
    else:
        print("🍭 未使用代理，直连访问")

    with SB(**sb_kwargs) as sb:
        try:
            ip = get_current_ip(PROXY_SERVER if IS_PROXY else "")
            print(f"📍 当前出口IP: {ip}")
        except Exception as e:
            print(f"⚠️ 获取出口 IP 失败: {e}")

        login_ok = False
        login_error = "Password 登录失败"

        # 优先 Cookie 登录跳过 Turnstile; 失败再账号密码登录 (最多 3 轮, 没过不硬提交)
        login_ok = try_cookie_login(sb)
        if not login_ok and EMAIL and PASSWORD:
            print("🚀 启动浏览器...")
            for attempt in range(1, 4):
                try:
                    print(f"🌐 访问 {BASE_URL}/login (第 {attempt} 次尝试)")
                    sb.open(f"{BASE_URL}/login")
                    sb.wait_for_ready_state_complete()
                    sb.sleep(3)
                    sb.click('button[type="submit"]')  # Continue with email, 展开邮箱表单
                    # 等密码框渲染出来再填, 不靠固定 sleep
                    for _ in range(20):
                        if sb.is_element_present('input[type="password"]'):
                            break
                        sb.sleep(1)
                    print("📧 填写邮箱...")
                    sb.input('input[type="email"]', EMAIL)
                    sb.sleep(1 + random.uniform(0, 1))
                    print("🔑 填写密码...")
                    sb.input('input[type="password"]', PASSWORD)
                    sb.sleep(2 + random.uniform(0, 2))

                    turnstile_ok = True
                    if wait_turnstile_present(sb):
                        turnstile_ok = handle_turnstile(sb)
                    else:
                        print("ℹ️ 未检测到 Turnstile")

                    if not turnstile_ok:
                        login_error = "Turnstile 人机验证未通过 (出口IP可能被标记)"
                        print(f"❌ 第 {attempt} 次尝试 Turnstile 未通过, 不提交登录")
                        if attempt < 3:
                            sb.sleep(5 + random.uniform(0, 5))
                            continue
                        break

                    sb.sleep(1)
                    sb.click('button[type="submit"]')  # Sign in
                    print("🖱️ 提交登录按钮")
                    sb.sleep(6)
                    sb.wait_for_ready_state_complete()
                    sb.open(f"{BASE_URL}/dash/billings")
                    sb.wait_for_ready_state_complete()
                    sb.sleep(3)
                    current_url = sb.get_current_url()
                    current_title = sb.get_title()
                    print(f"📝 当前URL: {current_url}, Title: {current_title}")

                    if "/dash/billings" in current_url and "/login" not in current_url and "error=" not in current_url:
                        login_ok = True
                        print("✅ Password 登录成功,当前已到达账单页")
                        break
                    login_error = f"登录后未到达账单页: {current_url}"
                    print(f"❌ Password 登录后仍未到达账单页，当前URL: {current_url}")
                    if attempt < 3:
                        sb.sleep(5 + random.uniform(0, 5))
                except Exception as e:
                    login_error = f"登录过程异常: {type(e).__name__}: {str(e)[:120]}"
                    print(f"❌ Password 登录过程异常: {type(e).__name__}: {str(e)[:150]}")
                    if attempt < 3:
                        sb.sleep(5 + random.uniform(0, 5))

        if not login_ok:
            send_telegram_message(format_notification("❌ 登录失败", error=login_error))
            return

        # 提取当前到期日期 (等套餐栏渲染完再抓, 中英文界面都支持)
        billing_text = wait_billing_content(sb)
        current_expiry = get_expiry_from_dom(sb) or extract_expiry_date(billing_text)
        if current_expiry:
            print(f"📅 当前到期日期: {current_expiry}")
        else:
            print("⚠️ 未能提取当前到期日期")

        # 寻找外部续期按钮 / 冷却倒计时 (中英文文案都认)
        outer_renew_selector = None
        countdown_text = None
        _kind, _cd, _btn_text, _sel = find_renew_state(sb, billing_text)
        if _kind == "cooldown":
            countdown_text = _cd
            print(f"⏳ 续期冷却中, 未到续期时间: '{_btn_text}' 倒计时 {_cd}")
        elif _kind == "renew":
            outer_renew_selector = _sel
            print(f"✅ 续期按钮可用: '{_btn_text}'")
        else:
            log_buttons(sb)

        # 点击外部续期按钮等待弹窗
        if outer_renew_selector:
            print("🔄 点击外部续期按钮，等待验证窗口...")
            try:
                sb.sleep(2)
                sb.click(outer_renew_selector)
                sb.sleep(15)  # 等待模态框加载，可能因网络因素加载慢
            except Exception as e:
                print(f"❌ 点击外部按钮失败: {e}")
                send_telegram_message(format_notification("❌ 续期失败", error="点击外部续期按钮出错"))
                return

            # 处理弹窗中的 Turnstile
            turnstile_passed = True  # 未检测到 Turnstile 时视为无需验证
            if wait_turnstile_present(sb):
                turnstile_passed = handle_turnstile(sb)
                if not turnstile_passed:
                    print("❌ Turnstile 验证失败，尝试兜底点击...")
                    try:
                        sb.cdp.click_captcha()  # 再次尝试点击 Turnstile 验证
                        sb.sleep(4)
                        turnstile_passed = bool(turnstile_token(sb))
                    except Exception as e:
                        print(f"⚠️ 兜底点击失败: {e}")
                    # sb.save_screenshot("turnstile_failed.png")
            else:
                print("ℹ️ 未检测到 Turnstile")

            if not turnstile_passed:
                print("❌ Turnstile 验证最终未通过，脚本退出")
                send_telegram_message(format_notification("❌ 续期失败", error="Turnstile 验证未通过"))
                return

            # 点击续期按钮
            print("⏳ 等待续期按钮可用并点击...")
            time.sleep(5) 

            modal_button_clicked = False
            try:
                selector, modal_text = find_modal_renew_button(sb)
                if not selector:
                    selector = 'div[role="dialog"] button.btn-primary'
                sb.click(selector, timeout=8)
                modal_button_clicked = True
                print(f"✅ 已点击续期按钮: '{modal_text}'")
            except Exception as e:
                print(f"续期按钮点击失败: {e}")
                log_buttons(sb)

            sb.sleep(5)
            sb.refresh()
            print("⏳ 等待新的过期时间...")
            sb.wait_for_ready_state_complete()
            sb.sleep(3)

            # 提取新的到期日期和倒计时
            try:
                new_page_text = sb.get_page_text() + "\n" + sb.get_page_source()
            except Exception:
                new_page_text = sb.get_page_source()
            new_expiry = get_expiry_from_dom(sb) or extract_expiry_date(new_page_text)
            new_match = re.search(COOLDOWN_RE, new_page_text, re.I)
            if new_match:
                new_countdown = new_match.group(1) or new_match.group(2)
                print(f"✅ 续期成功！新的倒计时: {new_countdown}")
                if new_expiry:
                    print(f"📅 新的到期日期: {new_expiry}")
                send_telegram_message(
                    format_notification(
                        "✅ 续期成功",
                        extra=f"⏱️ 可续期时间: {format_countdown(new_countdown)}后",
                        expiry_date=new_expiry or "（未获取到）"
                    )
                )
            else:
                if re.search(r"Renewed for 4 days|Plan rescued|已续期|续期成功", new_page_text, re.I):
                    print("✅ 续期成功 (页面已显示成功提示)")
                    send_telegram_message(
                        format_notification(
                            "✅ 续期成功",
                            extra="页面已显示续期成功",
                            expiry_date=new_expiry or current_expiry or "（未获取到）"
                        )
                    )
                elif new_expiry and new_expiry != current_expiry:
                    print(f"✅ 续期成功，到期日期已更新为: {new_expiry}")
                    send_telegram_message(
                        format_notification(
                            "✅ 续期成功",
                            extra="到期日期已更新",
                            expiry_date=new_expiry
                        )
                    )
                else:
                    print("⚠️ 续期结果未知，到期日期未变化，请手动检查")
                    send_telegram_message(
                        format_notification(
                            "⚠️ 续期可能未成功",
                            extra="请登录后台检查",
                            expiry_date=current_expiry or "（未获取到）"
                        )
                    )

        else:
            if countdown_text:
                friendly = format_countdown(countdown_text)
                print(f"⏳ 未到续期时间，倒计时: {countdown_text} ({friendly})")
                send_telegram_message(
                    format_notification(
                        "⏳ 未到续期时间",
                        extra=f"⏱️ 可续期时间: {friendly}后",
                        expiry_date=current_expiry or "（未获取到）"
                    )
                )
            elif is_no_deployment(billing_text):
                print("ℹ️ 账号暂无部署, 无需续期 (部署后才开始4天周期)")
                send_telegram_message(
                    format_notification(
                        "ℹ️ 无需续期",
                        extra="账号暂无部署，部署后才开始4天续期周期",
                        expiry_date=current_expiry or "（无部署，无到期日）"
                    )
                )
            else:
                print("ℹ️ 未找到续期按钮或倒计时，状态未知")
                send_telegram_message(
                    format_notification(
                        "⚠️ 状态未知",
                        extra="未找到续期按钮/倒计时，请手动检查账单页",
                        expiry_date=current_expiry or "（未获取到）"
                    )
                )

        print("🏁 脚本执行完毕")

if __name__ == "__main__":
    main()
