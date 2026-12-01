"""
Cảnh báo cho người dùng web – bật ở trang Watchlist (Danh mục theo dõi), nhận qua WEB, qua BOT Telegram hoặc cả hai.

  Kênh web : mọi trang hiện thông báo nổi (toast) khi có cảnh báo mới của phiên đang xem; trang Watchlist liệt kê đủ.
             Trong giờ giao dịch trang tự làm mới theo phiên tạm tính (~2 phút) nên cảnh báo đến gần thời gian thực.
  Kênh bot : máy cá nhân → bật thẳng cho quản trị viên (TELEGRAM_CHAT_IDS); bản công khai → nút mở bot kèm cài đặt
             (t.me/<bot>?start=al_…), bot ghi nhận loại cảnh báo, độ nhạy và danh mục riêng của người dùng.

Quy tắc:
  • Luật 1–9 của src/analytics/alerts.py (đã kiểm định bằng backtest, ngưỡng trong settings.yaml) – dùng chung với bot/PDF.
  • Bổ sung cho danh mục theo ĐỘ NHẠY người dùng chọn (ngưỡng giống bot – src/bot/monitor.py LEVELS): mã giảm/tăng mạnh,
    nằm sàn, thủng đáy 20 phiên; VN-Index vượt ngưỡng ±%, độ rộng yếu.
Thông tin mô tả trạng thái, không phải khuyến nghị đầu tư.
"""
from __future__ import annotations

import json
from typing import Dict, List

import pandas as pd
import streamlit as st

from src.app import data_access as da
from src.common import fmt
from src.common.config import abs_path, env, get, public_mode

STORE = abs_path("data/web_alerts.json")
DEFAULT = {"on": False, "channel": "web", "market": True, "watch": True, "level": "Vừa"}
CHANNELS = {"web": "Trên web", "bot": "Qua bot", "both": "Cả hai"}
LEVEL_CODE = {"Thấp": "T", "Vừa": "V", "Cao": "C"}
ICON = {"high": "🚨", "medium": "⚠️", "low": "ℹ️", "system": "🛰"}


# ── cài đặt ───────────────────────────────────────────────────────────────────
def prefs() -> Dict:
    """Bản công khai: cài đặt riêng của phiên trình duyệt. Máy cá nhân: lưu data/web_alerts.json (giữ khi tải lại)."""
    if "alert_prefs" not in st.session_state:
        saved = {}
        if not public_mode():
            try:
                saved = json.loads(STORE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
        st.session_state["alert_prefs"] = migrate(saved)
    return st.session_state["alert_prefs"]


def migrate(saved: Dict) -> Dict:
    """Cài đặt đã lưu → mô hình hiện tại (một công tắc `on` + `channel`); bản cũ lưu hai công tắc web/bot riêng."""
    pf = {**DEFAULT, **{k: v for k, v in (saved or {}).items() if k in DEFAULT}}
    if "on" not in (saved or {}) and ("web" in (saved or {}) or "bot" in (saved or {})):
        w, b = bool(saved.get("web")), bool(saved.get("bot"))
        pf["on"] = w or b
        pf["channel"] = "both" if w and b else "bot" if b else "web"
    if pf["channel"] not in CHANNELS:
        pf["channel"] = "web"
    return pf


def via_web(pf: Dict) -> bool:
    return bool(pf.get("on")) and pf.get("channel", "web") in ("web", "both")


def via_bot(pf: Dict) -> bool:
    return bool(pf.get("on")) and pf.get("channel", "web") in ("bot", "both")


def save(pf: Dict) -> None:
    st.session_state["alert_prefs"] = pf
    if not public_mode():
        try:
            STORE.parent.mkdir(parents=True, exist_ok=True)
            STORE.write_text(json.dumps(pf, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass


def bot_link(pf: Dict, wl: List[str]) -> str:
    user = str(get("telegram.bot_username", "") or "").lstrip("@")
    if not user:
        return ""
    syms = [s for s in wl if s.isalnum()][:12]
    payload = f"al_{int(pf['market'])}{int(pf['watch'])}_{LEVEL_CODE[pf['level']]}" + "".join(f"_{s}" for s in syms)
    while len(payload) > 64 and syms:                    # giới hạn tham số start của Telegram: 64 ký tự
        syms.pop()
        payload = f"al_{int(pf['market'])}{int(pf['watch'])}_{LEVEL_CODE[pf['level']]}" + "".join(f"_{s}" for s in syms)
    return f"https://t.me/{user}?start={payload}"


def admin_chats() -> List[str]:
    return [c.strip() for c in str(env("TELEGRAM_CHAT_IDS") or "").split(",") if c.strip()]


def sync_bot_admin(pf: Dict) -> int:
    """Máy cá nhân: bật/tắt cảnh báo bot cho quản trị viên theo cài đặt web."""
    from src.bot import monitor
    n = 0
    for c in admin_chats():
        cur = monitor.prefs(c)
        types = dict(cur["types"], market=bool(pf["market"]), watch=bool(pf["watch"]))
        monitor.set_pref(c, on=via_bot(pf), types=types, level=pf["level"])
        n += 1
    return n


# ── tính cảnh báo ─────────────────────────────────────────────────────────────
def _item(key: str, kind: str, prio: str, text: str, why: str = "") -> Dict:
    return {"key": key, "kind": kind, "prio": prio, "icon": ICON.get(prio, "•"), "text": text, "why": why}


@st.cache_data(ttl=60, show_spinner=False)
def _compute(date, wl: tuple, level: str, v: str) -> List[Dict]:
    from src.analytics import alerts as AL
    from src.bot.monitor import LEVELS
    from src.data import live
    d = pd.Timestamp(date)
    path = live.LIVE_DB if da._live_date() is not None and d == da._live_date() else None
    out: List[Dict] = []
    ctx = AL.context_for(d, path=path, watch=list(wl))
    if ctx is None:
        return out
    for a in AL.evaluate(ctx["day"], ctx["leaders"], ctx["flow"], ctx["wl"], lead_set=ctx["lead_set"]):
        kind = AL._bucket(a)
        if kind == "system":
            continue
        out.append(_item(f"r{a['rule_no']}:{a['symbol']}", kind, a["priority"], a["message"], AL.WHY.get(int(a["rule_no"]), "")))
    lv = LEVELS.get(level, LEVELS["Vừa"])
    x = ctx["day"]
    r = x.get("r_vni_pct")
    if r is not None and not pd.isna(r) and abs(r) >= lv["idx"][0] and not any(i["key"].startswith("r9:") for i in out):
        out.append(_item("m:vni", "market", "high" if abs(r) >= lv["idx"][1] else "medium",
                         f"VN-Index {fmt.pct(r)} ({fmt.num(x.get('dI'), 2, True)} điểm) – vượt ngưỡng ±{fmt.num(lv['idx'][0], 1)}% "
                         f"của độ nhạy {level}", "biến động chỉ số đủ lớn để ảnh hưởng phần lớn danh mục."))
    pu = x.get("pct_up")
    if pu is not None and not pd.isna(pu) and pu <= 25:
        out.append(_item("m:breadth", "market", "medium", f"Độ rộng yếu: chỉ {fmt.num(pu, 0)}% số mã HOSE tăng giá",
                         "đa số cổ phiếu giảm – danh mục thông thường dễ giảm dù chỉ số có thể đứng giá."))
    s = da.stock_day(d)
    s = s[s["symbol"].isin(wl) & s["is_valid"].fillna(False)]
    for t in s.itertuples():
        ret = t.ret * 100 if pd.notna(t.ret) else None
        if bool(getattr(t, "is_floor", False)):
            out.append(_item(f"w:floor:{t.symbol}", "watch", "high", f"{t.symbol} giảm sàn ({fmt.pct(ret)})",
                             "mã nằm sàn – thanh khoản bán có thể bị kẹt."))
        elif ret is not None and ret <= -lv["stk"][0]:
            out.append(_item(f"w:drop:{t.symbol}", "watch", "high" if ret <= -lv["stk"][1] else "medium",
                             f"{t.symbol} giảm {fmt.pct(ret)} – vượt ngưỡng −{fmt.num(lv['stk'][0], 1)}% của độ nhạy {level}",
                             "mã trong danh mục giảm mạnh hơn mức dao động bạn chọn."))
        elif ret is not None and ret >= lv["stk"][1]:
            out.append(_item(f"w:jump:{t.symbol}", "watch", "low", f"{t.symbol} tăng {fmt.pct(ret)}",
                             "mã trong danh mục tăng mạnh bất thường."))
        if bool(getattr(t, "new_low20", False)):
            out.append(_item(f"w:low20:{t.symbol}", "watch", "medium", f"{t.symbol} thủng đáy 20 phiên (giá {fmt.price(t.close)})",
                             "giá xuống dưới vùng thấp nhất 1 tháng – xu hướng ngắn hạn suy yếu."))
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda i: (order.get(i["prio"], 3), i["kind"] != "watch"))


def compute(date, wl: List[str], pf: Dict) -> List[Dict]:
    items = _compute(pd.Timestamp(date), tuple(wl), pf["level"], da._lv())
    return [i for i in items if pf.get(i["kind"], True)]


# ── hiển thị ──────────────────────────────────────────────────────────────────
def toasts() -> None:
    """Gọi ở main.py cho mọi trang: hiện thông báo nổi cho cảnh báo MỚI của phiên mới nhất (mỗi cảnh báo 1 lần/phiên trình duyệt)."""
    pf = prefs()
    if not via_web(pf) or not da.ready():
        return
    try:
        sess = da.sessions()
        items = compute(sess[-1], da.watchlist(), pf)
    except Exception:  # noqa: BLE001 – cảnh báo không được làm hỏng trang
        return
    seen = st.session_state.setdefault("alert_seen", set())
    new = [i for i in items if f"{sess[-1]:%Y%m%d}|{i['key']}" not in seen]
    for i in new[:3]:
        st.toast(f"{i['icon']} {i['text']}", icon=None)
    if len(new) > 3:
        st.toast(f"🔔 Còn {len(new) - 3} cảnh báo khác – xem ở trang Watchlist")
    seen.update(f"{sess[-1]:%Y%m%d}|{i['key']}" for i in new)




# ── nút chuông + bảng cảnh báo (trang Watchlist) ──────────────────────────────
def n_signals(date, wl: List[str]) -> int:
    try:
        return len(compute(date, wl, prefs()))
    except Exception:  # noqa: BLE001 – nút chuông không được làm hỏng trang
        return 0


def bell(date, wl: List[str]) -> bool:
    """Nút chuông ở góc phải phần danh mục. Bấm để mở / đóng bảng cảnh báo; trả về True nếu đang mở."""
    pf = prefs()
    opened = bool(st.session_state.get("al_open"))
    n = n_signals(date, wl)
    label = f"{'🔔' if pf['on'] else '🔕'} Cảnh báo" + (f"  ·  {n}" if n else "")
    tip = ("Đang bật · nhận " + CHANNELS[pf["channel"]].lower() if pf["on"] else "Đang tắt – bấm để bật") + \
          (f" · phiên này có {n} tín hiệu" if n else " · phiên này chưa có tín hiệu nào")
    if st.button(label, key="al_toggle", width="stretch", help=tip, type="primary" if opened else "secondary"):
        opened = not opened
        st.session_state["al_open"] = opened
    return opened


def panel(date, wl: List[str]) -> None:
    """Bảng cảnh báo (chỉ hiện khi bấm nút chuông): 1 công tắc bật/tắt + chọn kênh; chi tiết nằm trong Cài đặt mở rộng."""
    from src.app.components import widgets as W
    from src.app.components.ui import esc, md
    pf = dict(prefs())
    with W.card("p5_alerts"):
        W.title("🔔 Cảnh báo thị trường & danh mục",
                "Báo khi thị trường biến động mạnh hoặc mã trong danh mục có vấn đề")
        c1, c2 = st.columns([1, 1.6], gap="medium", vertical_alignment="center")
        with c1:
            pf["on"] = st.toggle("Bật cảnh báo", value=pf["on"], key="al_on")
        with c2:
            ch = st.segmented_control("Kênh nhận", list(CHANNELS), format_func=lambda k: CHANNELS[k],
                                      default=pf["channel"], key="al_ch", disabled=not pf["on"],
                                      help="Trên web: thông báo nổi ở mọi trang · Qua bot: tin nhắn Telegram")
            pf["channel"] = ch or pf["channel"]
        with st.expander("⚙️ Cài đặt mở rộng – loại cảnh báo, độ nhạy, kết nối bot", expanded=False):
            e1, e2 = st.columns([1.2, 1], gap="medium")
            with e1:
                md('<div class="tc-sub" style="margin-bottom:2px"><b>Loại cảnh báo</b></div>')
                pf["market"] = st.checkbox("Thị trường biến động", value=pf["market"], key="al_mk",
                                           help="VN-Index biến động mạnh, chỉ số do ít mã kéo, độ vênh cao, khối ngoại bất "
                                                "thường, độ rộng yếu")
                pf["watch"] = st.checkbox("Danh mục có vấn đề", value=pf["watch"], key="al_wt",
                                          help="Mã trong danh mục giảm mạnh / nằm sàn / thủng đáy 20 phiên, khối ngoại bất "
                                               "thường, lệch khỏi thị trường")
            with e2:
                md('<div class="tc-sub" style="margin-bottom:2px"><b>Độ nhạy</b></div>')
                pf["level"] = st.radio("Độ nhạy", ["Thấp", "Vừa", "Cao"], index=["Thấp", "Vừa", "Cao"].index(pf["level"]),
                                       horizontal=True, key="al_lv", label_visibility="collapsed",
                                       help="Thấp: VN-Index ±1,5% · mã ±5% | Vừa: ±1% · ±3% | Cao: ±0,7% · ±2%")
            if via_bot(pf):
                if public_mode() or not admin_chats():
                    link = bot_link(pf, wl)
                    if link:
                        st.link_button("📲 Mở bot Telegram để bật cảnh báo", link, type="primary")
                        st.caption(f"Bấm nút → Telegram mở @{get('telegram.bot_username')} → bấm **Start**. Bot ghi nhận loại "
                                   f"cảnh báo, độ nhạy và danh mục hiện tại ({', '.join(wl[:12]) or 'danh mục chung'}). "
                                   "Đổi danh mục trên web thì bấm lại nút này để cập nhật.")
                    else:
                        st.caption("Chưa cấu hình tên bot (telegram.bot_username).")
                else:
                    st.caption(f"✅ Đã bật cảnh báo bot cho {len(admin_chats())} quản trị viên (TELEGRAM_CHAT_IDS). "
                               "Bot quét ~2 phút/lần trong phiên, mỗi tín hiệu tối đa 1 lần/ngày.")
            st.caption("Quy tắc: luật 1–9 đã kiểm định bằng backtest (trang Kiểm chứng) + ngưỡng giá theo độ nhạy. "
                       "Thông tin mô tả trạng thái, không phải khuyến nghị đầu tư.")
        if pf != prefs():
            save(pf)
            if not public_mode() and admin_chats():
                try:
                    sync_bot_admin(pf)
                except Exception as exc:  # noqa: BLE001
                    st.warning(f"Chưa cập nhật được cài đặt bot: {exc}")
        if not (pf["market"] or pf["watch"]):
            st.caption("Chưa chọn loại cảnh báo nào trong Cài đặt mở rộng.")
            return
        items = compute(date, wl, pf)
        note = "" if via_web(pf) else " · bật công tắc và chọn kênh <i>Trên web</i> để nhận thông báo nổi ở mọi trang"
        md(f'<div class="tc-sub" style="margin:8px 0 4px"><b>Tín hiệu phiên {pd.Timestamp(date):%d/%m/%Y}</b> · '
           f'{len(items)} tín hiệu{note}</div>')
        if not items:
            md('<div class="tc-note">✅ Không có tín hiệu nào vượt ngưỡng – thị trường và danh mục ở trạng thái bình thường.</div>')
        for i in items:
            tag = "Danh mục" if i["kind"] == "watch" else "Thị trường"
            md(f'<div style="padding:7px 10px;margin:4px 0;border-radius:8px;border:1px solid var(--ffr-border, #E2E8F0);'
               f'font-size:14.5px">{i["icon"]} <b>[{tag}]</b> {esc(i["text"])}'
               + (f'<div style="font-size:13px;color:var(--ffr-muted);margin-top:2px">Vì sao quan trọng: {esc(i["why"])}</div>'
                  if i["why"] else "") + '</div>')
