"""
Bot Telegram (bước B10.1–B10.2) – python-telegram-bot, giao diện nút bấm + thanh Menu.

    python -m src.bot.bot

• Thanh Menu (nút "Menu" cạnh ô chat) liệt kê lệnh; menu chính dạng nút bấm; mỗi tin có nút điều hướng.
• Gõ thẳng mã (vd. FPT) → thẻ phân tích + nút Biểu đồ / Theo dõi.
• Lệnh: /menu /market /leaders /foreign /outlook /stock <mã> /chart <mã> /watch /add <mã> /remove <mã>
  /diag /report /status /help.
• Quản trị viên = chat_id trong TELEGRAM_CHAT_IDS: dùng mọi chức năng. Chế độ khách (telegram.guest_mode, mặc định bật):
  ai bấm Start cũng xem được bản tin, thẻ mã, chẩn đoán, PDF và tự bật/tắt cảnh báo cho chính mình; khách KHÔNG sửa được
  danh mục chung, KHÔNG gọi SSI trực tiếp (nến 1 phút) và bị giới hạn tần suất. Mọi tin kết thúc bằng câu miễn trừ.
  Không có chức năng đặt lệnh.
"""
from __future__ import annotations

import asyncio
import html as html_lib
import re
import sys
import time
from pathlib import Path
from typing import Dict, Optional

from src.bot import messages as M
from src.bot.telegram_api import chat_ids, token
from src.common.config import get
from src.common.logging import get_logger

log = get_logger(__name__)

COMMANDS = [("menu", "🏠 Menu chính"), ("market", "📊 Tổng quan thị trường"), ("leaders", "🏁 Mã dẫn dắt VN-Index"),
            ("foreign", "🌏 Dòng vốn khối ngoại"), ("outlook", "🔮 Triển vọng 5 & 20 phiên"),
            ("stock", "📈 Phân tích một mã: /stock FPT"), ("intra", "⏱ Giá từng phút trong phiên: /intra FPT"),
            ("sector", "🏭 Ngành của mã: /sector FPT"), ("chart", "🖼 Biểu đồ ngày: /chart FPT"),
            ("alerts", "🔔 Cảnh báo tự động: bật/tắt, chọn loại, độ nhạy"), ("watch", "👁 Danh mục theo dõi"), ("add", "➕ Thêm mã: /add FPT"), ("remove", "➖ Bỏ mã: /remove FPT"),
            ("diag", "🧭 Chẩn đoán phiên"), ("report", "📄 PDF báo cáo gần nhất"),
            ("status", "🛰 Tình trạng dữ liệu"), ("legend", "📖 Giải thích ký hiệu, thuật ngữ"), ("help", "❓ Hướng dẫn")]

_CTX: Dict = {"t": 0.0, "d": None, "ctx": None}


def ctx_cached() -> Optional[Dict]:
    """context.build() tốn vài giây – giữ 5 phút hoặc tới khi có phiên mới."""
    from src.reports import context
    d = context.latest_date()
    if _CTX["ctx"] is None or _CTX["d"] != d or time.time() - _CTX["t"] > 300:
        _CTX.update(ctx=context.build(d), d=d, t=time.time())
    return _CTX["ctx"]


def _disc(text: str) -> str:
    return f"{text}\n\n<i>— {get('app.bot_disclaimer')}</i>"


def main() -> None:
    from telegram import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonCommands, Update)
    from telegram.constants import ParseMode
    from telegram.error import BadRequest
    from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters)

    if not token():
        print("Thiếu TELEGRAM_BOT_TOKEN trong .env (tạo bot qua @BotFather).")
        sys.exit(1)
    from src.bot import runtime as _rt
    if _rt.bot_process():                                 # Task Scheduler + chạy tay: chỉ một bản bot (tránh Conflict)
        print("Bot đã đang chạy trên máy này – thoát.")
        return
    allowed = set(chat_ids())                              # quản trị viên
    guest_mode = bool(get("telegram.guest_mode", True))
    g_max, g_win = int(get("telegram.guest_rate_max", 30)), float(get("telegram.guest_rate_window_sec", 600))
    guest_hits: Dict[str, list] = {}
    ADMIN_ONLY = {"add", "rm", "remove", "intra"}           # sửa danh mục chung · gọi SSI REST ngay lúc bấm

    def kb(rows) -> Optional[InlineKeyboardMarkup]:
        return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=c[:64]) for t, c in r] for r in rows if r]) if rows else None

    async def send(update: Update, text: str, rows=None, edit: bool = False):
        markup = kb(rows)
        body = _disc(text)[:4090]
        q = update.callback_query
        if edit and q is not None:
            try:
                await q.edit_message_text(body, parse_mode=ParseMode.HTML, reply_markup=markup, disable_web_page_preview=True)
                return
            except BadRequest as exc:              # tin là ảnh/tài liệu hoặc nội dung không đổi → gửi tin mới
                if "not modified" in str(exc).lower():
                    return
        try:
            await update.effective_chat.send_message(body, parse_mode=ParseMode.HTML, reply_markup=markup,
                                                     disable_web_page_preview=True)
        except BadRequest as exc:                  # HTML lỗi → vẫn gửi nội dung dạng chữ thường, không để người dùng thấy lỗi
            log.error("HTML Telegram lỗi (%s) – gửi dạng chữ thường", exc)
            plain = html_lib.unescape(re.sub(r"<[^>]+>", "", body))
            await update.effective_chat.send_message(plain[:4090], reply_markup=markup, disable_web_page_preview=True)

    def guard(fn):
        async def wrap(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
            cid = str(update.effective_chat.id)
            is_admin = cid in allowed
            if not is_admin and not guest_mode:          # tắt chế độ khách → chỉ quản trị viên
                log.warning("Từ chối chat_id không đăng ký")
                return
            if not is_admin:
                from src.bot import monitor
                if not monitor.known(cid):                # khách mới: cảnh báo tự động TẮT cho tới khi tự bật
                    monitor.set_pref(cid, on=False)
                now_s = time.monotonic()
                hits = [t for t in guest_hits.get(cid, []) if now_s - t < g_win]
                if len(hits) >= g_max:
                    if update.callback_query is not None:
                        await update.callback_query.answer("Bạn thao tác quá nhanh – thử lại sau ít phút.", show_alert=False)
                    return
                guest_hits[cid] = hits + [now_s]
                ctx.user_data["guest"] = True
            else:
                ctx.user_data["guest"] = False
            if update.callback_query is not None:
                await update.callback_query.answer()
            try:
                await fn(update, ctx)
            except Exception as exc:  # noqa: BLE001
                log.error("Lỗi lệnh bot: %s", exc)
                busy = "lock" in str(exc).lower() or "being used" in str(exc).lower()
                msg = ("⏳ Dữ liệu đang được cập nhật – thử lại sau ít phút." if busy
                       else f"⚠️ Không xử lý được yêu cầu: {type(exc).__name__}")
                await update.effective_chat.send_message(msg, reply_markup=kb(M.BACK))
        return wrap

    # ── trang nội dung (dùng chung cho lệnh và nút) ───────────────────────────
    async def page(update: Update, name: str, arg: str = "", edit: bool = False):
        if name in ADMIN_ONLY and str(update.effective_chat.id) not in allowed:
            msg = ("Chế độ khách chỉ xem: danh mục theo dõi chung do quản trị viên quản lý. Bạn vẫn xem được thẻ phân tích "
                   "của mọi mã – gõ mã, ví dụ <code>FPT</code>." if name != "intra" else
                   "Nến 1 phút gọi SSI trực tiếp nên chỉ dành cho quản trị viên. Xem biểu đồ ngày bên dưới.")
            sym = (arg or "").upper()
            rows = [[("📈 Thẻ phân tích", f"stock:{sym}"), ("📊 Biểu đồ ngày", f"chart:{sym}")], [("🏠 Menu", "menu")]] if sym \
                else [[("🏠 Menu", "menu")]]
            await send(update, msg, rows, edit)
            return
        if name == "menu":
            await send(update, M.menu_text(), M.MENU, edit)
        elif name == "help":
            await send(update, M.HELP, M.MENU, edit)
        elif name == "diag":
            text, rows = M.diagnosis(ctx_cached())
            await send(update, text, rows, edit)
        elif name == "legend":
            await send(update, M.LEGEND, M.BACK, edit)
        elif name in ("market", "leaders", "foreign", "outlook"):
            text, rows = getattr(M, name)(ctx_cached(), with_buttons=True)
            await send(update, text, rows, edit)
        elif name == "watch":
            text, rows = M.watch(None, ctx_cached(), with_buttons=True)
            await send(update, text, rows, edit)
        elif name == "stock":
            text, rows = M.stock_card(arg, ctx_cached())
            await send(update, text, rows, edit)
        elif name in ("alerts", "al"):
            from src.bot import monitor
            cid = str(update.effective_chat.id)
            if name == "al":
                act, _, val = arg.partition(":")
                if act == "how":
                    text, rows = monitor.mechanism_text(cid)
                    await send(update, text, rows)
                    return
                if act == "scan":
                    await update.effective_chat.send_action("typing")
                    text, rows = await asyncio.to_thread(monitor.preview, cid)
                    await send(update, text, rows)
                    return
                if act in ("on", "off"):
                    monitor.set_pref(cid, on=act == "on")
                elif act == "t" and val in monitor.TYPES:
                    monitor.set_pref(cid, type=val)
                elif act == "lv" and val in monitor.LEVELS:
                    monitor.set_pref(cid, level=val)
            text, rows = monitor.settings_view(cid)
            await send(update, text, rows, edit=name == "al")      # đổi cài đặt → cập nhật ngay trên tin cài đặt
        elif name == "sec":
            text, rows = M.sector_card(arg, ctx_cached())
            await send(update, text, rows, edit)
        elif name == "intra":
            from src.bot import intraday
            sym = arg.upper()
            await update.effective_chat.send_action("upload_photo")
            df, d = intraday.fetch(sym)                 # gọi SSI FastConnect V3 ngay lúc bấm
            if df.empty:
                await send(update, f"⏱ SSI chưa trả nến 1 phút cho <b>{html_lib.escape(sym)}</b> trong 7 ngày gần nhất.",
                           [[("📈 Thẻ phân tích", f"stock:{sym}"), ("🏠 Menu", "menu")]])
                return
            ref, lbl = intraday.reference(sym, d)
            sm = {**intraday.summary(df, ref), "ref_lbl": lbl}
            img = intraday.chart(df, sym, d, ref)
            back = [[("🔄 Cập nhật", f"intra:{sym}"), ("📈 Thẻ phân tích", f"stock:{sym}")],
                    [("📊 Biểu đồ ngày", f"chart:{sym}"), ("🏠 Menu", "menu")]]
            await update.effective_chat.send_photo(img, caption=M.intraday_caption(sym, sm, d)[:1024],
                                                   parse_mode=ParseMode.HTML, reply_markup=kb(back))
        elif name == "pf":                                  # nút cũ (tối ưu danh mục đã bỏ) → chẩn đoán phiên
            text, rows = M.diagnosis(ctx_cached())
            await send(update, text, rows, edit)
        elif name == "status":
            await send(update, M.status(), M.BACK, edit)
        elif name == "chart":
            from src.bot import charts
            sym = (arg or "VNINDEX").upper()
            img = charts.index_chart(sym) if sym in ("VNINDEX", "VN30") else charts.stock_chart(sym)
            back = [[("📈 Thẻ phân tích", f"stock:{sym}"), ("⏱ Trong phiên", f"intra:{sym}"), ("🏠 Menu", "menu")]] \
                if sym not in ("VNINDEX", "VN30") \
                else [[("📊 Thị trường", "market"), ("🏠 Menu", "menu")]]
            await update.effective_chat.send_photo(img, caption=f"🖼 {sym} – giá, MA20/MA50, khối lượng, khối ngoại ròng",
                                                   reply_markup=kb(back))
        elif name == "report":
            p = M.latest_report()
            if not p or not Path(p).exists():
                await send(update, "📄 Chưa có báo cáo PDF – xuất ở trang 'Báo cáo &amp; Telegram'.", M.BACK, edit)
                return
            with open(p, "rb") as f:
                await update.effective_chat.send_document(f, caption=f"📄 {Path(p).name}", reply_markup=kb(M.BACK))
        elif name in ("add", "rm"):
            from src.analytics import watchlist_impact as wi
            sym = arg.upper()
            if name == "add":
                wl = wi.get_watchlist()
                if len(wl) >= int(get("watchlist_max", 15)):
                    await send(update, f"⚠️ Danh mục đã đủ {len(wl)} mã – bỏ bớt trước khi thêm.", M.BACK)
                    return
                wi.add(sym, "thêm qua Telegram")
            else:
                wi.remove(sym)
            _CTX["ctx"] = None                         # danh mục đổi → tính lại hồ sơ watchlist
            text, rows = M.stock_card(sym, ctx_cached())
            note = f"✅ Đã {'thêm' if name == 'add' else 'bỏ'} <b>{sym}</b> {'vào' if name == 'add' else 'khỏi'} danh mục.\n\n"
            await send(update, note + text, rows, edit)

    # ── lệnh ──────────────────────────────────────────────────────────────────
    def cmd(name: str, need_arg: bool = False):
        @guard
        async def h(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
            arg = " ".join(ctx.args) if ctx.args else ""
            if need_arg and not arg:
                await send(update, f"Cú pháp: /{name} &lt;mã&gt;, ví dụ <code>/{name} FPT</code>", M.BACK)
                return
            if name == "remove":
                await page(update, "rm", arg.split()[0])
            elif name in ("stock", "chart", "add", "intra"):
                await page(update, name, arg.split()[0] if arg else "")
            elif name == "sector":
                await page(update, "sec", arg.split()[0])
            elif name == "start" and arg.startswith("al_"):          # bật cảnh báo từ trang Danh mục theo dõi trên web
                from src.bot import monitor
                pf = monitor.apply_web_link(str(update.effective_chat.id), arg)
                if pf is None:
                    await send(update, "Liên kết bật cảnh báo không hợp lệ – mở lại từ trang Danh mục theo dõi trên web.", M.MENU)
                else:
                    kinds = [t for k, t in (("market", "thị trường biến động"), ("watch", "danh mục có vấn đề"))
                             if pf["types"][k]]
                    await send(update, "🔔 <b>Đã bật cảnh báo tự động</b>\n━━━━━━━━━━━━━━━━━━\n"
                                       f"• Loại: {', '.join(kinds) or 'chỉ xu hướng cuối phiên'}\n• Độ nhạy: {pf['level']}\n"
                                       f"• Danh mục: {', '.join(pf['syms']) or 'danh mục chung của bot'}\n\n"
                                       "Bot tự nhắn khi có tín hiệu (trong phiên quét ~2 phút/lần, mỗi tín hiệu tối đa 1 lần/ngày). "
                                       "Đổi cài đặt bằng /alerts. Thông tin mô tả, không phải khuyến nghị đầu tư.", M.MENU)
            elif name == "start":
                await send(update, "👋 Xin chào! Đây là <b>FTSE Flow Radar</b> – radar dòng vốn ngoại và độ vênh thị trường "
                                   "giai đoạn nâng hạng FTSE.\n\n" + M.menu_text(), M.MENU)
            else:
                await page(update, name)
        return h

    last_press: Dict[tuple, float] = {}

    @guard
    async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        data = update.callback_query.data or "menu"
        key, now_s = (update.effective_chat.id, data), time.monotonic()
        if now_s - last_press.get(key, 0) < (20 if data == "report" else 3):     # bấm trùng → bỏ qua
            return
        last_press[key] = now_s
        name, _, arg = data.partition(":")
        await page(update, name, arg, edit=False)   # bấm nút = gửi tin MỚI, giữ tin cũ (giống gõ lệnh)

    @guard
    async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        t = (update.message.text or "").strip().upper()
        if re.fullmatch(r"[A-Z0-9]{3,4}", t):
            await page(update, "stock", t)
        else:
            await send(update, "Gõ một mã cổ phiếu (vd. <code>FPT</code>) hoặc chọn mục bên dưới.", M.MENU)

    async def monitor_loop(app: Application) -> None:
        """Cảnh báo tự động: quét 2 phút/lần trong phiên, sau phiên gửi tín hiệu xu hướng (src/bot/monitor.py)."""
        from src.bot import monitor
        await asyncio.sleep(15)
        while True:
            try:
                from src.data import autoupdate as _au
                await asyncio.to_thread(_au.start_recorder_if_session)   # bộ ghi WebSocket chết giữa phiên → bật lại
                targets = sorted(allowed) + (monitor.guest_subscribers(sorted(allowed)) if guest_mode else [])
                for cids, text, rows in await asyncio.to_thread(monitor.scan, targets):
                    for cid in cids:
                        try:
                            await app.bot.send_message(cid, _disc(text)[:4090], parse_mode=ParseMode.HTML,
                                                       reply_markup=kb(rows), disable_web_page_preview=True)
                        except BadRequest as exc:
                            log.error("Gửi cảnh báo lỗi HTML: %s", exc)
                            await app.bot.send_message(cid, html_lib.unescape(re.sub(r"<[^>]+>", "", text))[:4090],
                                                       reply_markup=kb(rows))
                        log.info("Đã gửi cảnh báo tự động tới chat %s", cid[-4:])
            except Exception as exc:  # noqa: BLE001 – kho đang cập nhật, mất mạng… → thử lại lượt sau
                log.warning("Lượt quét cảnh báo lỗi: %s", exc)
            await asyncio.sleep(monitor.interval())

    async def post_init(app: Application) -> None:
        from src.data import autoupdate
        autoupdate.start_recorder_if_session()
        au = autoupdate.start_if_behind()                 # tự tải phiên mới khi khởi động bot (tiến trình nền)
        log.info("Tự cập nhật khi khởi động bot: %s", au.get("state"))
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS])
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        log.info("Đã đăng ký %d lệnh vào thanh Menu", len(COMMANDS))
        if allowed or guest_mode:
            app.create_task(monitor_loop(app))
            log.info("Đã bật cảnh báo tự động (%d quản trị viên, chế độ khách %s)", len(allowed), "bật" if guest_mode else "tắt")

    app = Application.builder().token(token()).post_init(post_init).build()
    app.add_handler(CommandHandler("start", cmd("start")))
    for name, _ in COMMANDS:
        app.add_handler(CommandHandler(name, cmd(name, need_arg=name in ("stock", "add", "remove", "intra", "sector"))))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    if not allowed and not guest_mode:
        log.warning("TELEGRAM_CHAT_IDS trống và tắt chế độ khách – bot sẽ từ chối mọi tin nhắn")
        print("⚠️  TELEGRAM_CHAT_IDS trống và guest_mode tắt: bot từ chối mọi người.")
    log.info("Bot Telegram đang chạy (%d chat_id được phép)", len(allowed))
    print("🤖 FTSE Flow Radar bot đang chạy – Ctrl+C để dừng")
    from src.bot import runtime
    runtime.write_pid()                                   # trang "Bot Telegram" trên web đọc để biết bot đang chạy
    try:
        app.run_polling(allowed_updates=Update.ALL_TYPES)
    finally:
        runtime.clear_pid()


if __name__ == "__main__":
    main()
