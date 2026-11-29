"""Chế độ khách của bot Telegram: người lạ bấm Start được trả lời; khách không sửa được danh mục chung; khách mới có
cảnh báo tự động TẮT cho tới khi tự bật; giới hạn tần suất. Không cần token thật, không gọi mạng."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("telegram")


def _build(monkeypatch, tmp_path, admins=("111",), rate_max=30):
    from src.bot import bot, monitor
    from telegram.ext import Application
    monkeypatch.setattr(bot, "token", lambda: "123456:TEST-TOKEN-NOT-REAL")
    monkeypatch.setattr(bot, "chat_ids", lambda: list(admins))
    monkeypatch.setattr(monitor, "STORE", tmp_path / "bot_alerts.json")
    real_get = bot.get
    monkeypatch.setattr(bot, "get", lambda k, d=None: rate_max if k == "telegram.guest_rate_max" else real_get(k, d))
    holder = {}
    monkeypatch.setattr(Application, "run_polling", lambda self, **kw: holder.setdefault("app", self))
    from src.bot import runtime
    monkeypatch.setattr(runtime, "write_pid", lambda: None)
    monkeypatch.setattr(runtime, "clear_pid", lambda: None)
    monkeypatch.setattr(runtime, "bot_process", lambda: None)         # không phụ thuộc bot thật đang chạy trên máy
    bot.main()
    app = holder["app"]
    cmds = {}
    for h in app.handlers[0]:
        for c in getattr(h, "commands", []) or []:
            cmds[c] = h.callback
    return cmds, monitor


def _update(chat_id):
    chat = SimpleNamespace(id=int(chat_id), send_message=AsyncMock(), send_action=AsyncMock())
    return SimpleNamespace(effective_chat=chat, callback_query=None, message=None)


def _ctx(*args):
    return SimpleNamespace(args=list(args), user_data={})


def test_guest_can_start_and_is_not_subscribed(monkeypatch, tmp_path):
    cmds, monitor = _build(monkeypatch, tmp_path)
    up = _update("999")
    asyncio.run(cmds["start"](up, _ctx()))
    assert up.effective_chat.send_message.await_count == 1           # người lạ được trả lời
    assert "FTSE Flow Radar" in up.effective_chat.send_message.await_args.args[0]
    assert monitor.known("999") and monitor.prefs("999")["on"] is False  # cảnh báo tự động tắt cho tới khi tự bật
    assert monitor.guest_subscribers(["111"]) == []
    monitor.set_pref("999", on=True)
    assert monitor.guest_subscribers(["111"]) == ["999"]


def test_guest_cannot_edit_shared_watchlist(monkeypatch, tmp_path):
    cmds, _ = _build(monkeypatch, tmp_path)
    from src.analytics import watchlist_impact as wi
    add = MagicMock()
    monkeypatch.setattr(wi, "add", add)
    up = _update("999")
    asyncio.run(cmds["add"](up, _ctx("FPT")))
    add.assert_not_called()
    assert "Chế độ khách" in up.effective_chat.send_message.await_args.args[0]


def test_guest_rate_limit(monkeypatch, tmp_path):
    cmds, _ = _build(monkeypatch, tmp_path, rate_max=2)
    up = _update("999")
    for _ in range(4):
        asyncio.run(cmds["start"](up, _ctx()))
    assert up.effective_chat.send_message.await_count == 2            # lệnh thứ 3, 4 bị chặn


def test_admin_not_rate_limited_and_known(monkeypatch, tmp_path):
    cmds, monitor = _build(monkeypatch, tmp_path, rate_max=1)
    up = _update("111")
    for _ in range(3):
        asyncio.run(cmds["start"](up, _ctx()))
    assert up.effective_chat.send_message.await_count == 3
    assert not monitor.known("111")                                   # quản trị viên giữ mặc định (cảnh báo bật)
