"""
Thẻ (widget) dùng chung cho các trang Tổng quan thị trường, Dẫn dắt & độ vênh, Ra-đa khối ngoại – phong cách các
cổng thông tin chứng khoán phổ biến: khung thẻ + tiêu đề + thanh tab, mỗi thẻ là một bảng top 10 hoặc một biểu đồ nhỏ.
Toàn bộ số liệu đọc từ kho chỉ báo (SSI FastConnect V3); số liệu ngoài nguồn (P/E, hàng hóa, tỷ giá…) không hiển thị.

    with card("ten_the"):        # khung thẻ có viền, nền, bo góc (CSS div[class*="st-key-tcw"] trong theme.py)
        title("Tiêu đề", "dòng phụ")
        w_top(D)                   # hoặc nội dung tự vẽ
"""
from __future__ import annotations

from typing import Dict, List

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.analytics import outlook
from src.analytics.health import period_returns
from src.app import data_access as da
from src.app.components import charts, status_bar
from src.app.components.states import safe_block
from src.app.components.ui import esc, md, pal, plot
from src.app.theme import color_for
from src.common import fmt
from src.common.config import get

INDEX_ORDER = [("VNINDEX", "HOSE · VN-Index"), ("VN30", "VN30"), ("HNXINDEX", "HNX"), ("UPCOMINDEX", "UPCoM")]
WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]


@st.cache_data(ttl=60, show_spinner=False)
def load(session_date) -> Dict:
    d = pd.Timestamp(session_date)
    day = da.daily()
    day = day[pd.to_datetime(day["trade_date"]) <= d].copy()
    day["trade_date"] = pd.to_datetime(day["trade_date"])
    sess = [s for s in da.sessions() if s <= d]
    rng = da.stock_range(sess[-20], d) if len(sess) >= 20 else da.stock_range(sess[0], d)
    rng["trade_date"] = pd.to_datetime(rng["trade_date"])
    return {"date": d, "day": day.iloc[-1], "hist": day, "stock": da.stock_day(d), "leaders": da.leaders(d),
            "groups": da.groups(d), "range": rng, "sess": sess,
            "index": {c: da.index_hist(c) for c, _ in INDEX_ORDER}}


# ── khung thẻ ────────────────────────────────────────────────────────────────
def card(key: str):
    """Khung thẻ: container có key 'tcw_<key>' để CSS nhận diện (viền, nền, tab navy)."""
    return st.container(border=True, key=f"tcw_{key}")


def title(text: str, sub: str = "") -> None:
    md(f'<div class="tc-title">{esc(text)}</div>' + (f'<div class="tc-sub">{esc(sub)}</div>' if sub else ""))


def _chg(v, text: str) -> str:
    return f'<span style="color:{color_for(v, pal())};font-weight:600">{text}</span>'


def table(headers: List[str], rows: List[List[str]], left=(0, 1), height: int = 0) -> None:
    th = "".join(f'<th class="{"l" if i in left else ""}">{h}</th>' for i, h in enumerate(headers))
    tr = "".join("<tr>" + "".join(f'<td class="{"l" if i in left else ""}">{c}</td>' for i, c in enumerate(r)) + "</tr>"
                 for r in rows)
    style = f' style="max-height:{height}px;overflow:auto"' if height else ""
    md(f'<div class="tc-tw"{style}><table class="tc-t"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>')


def _sym(s: str) -> str:
    return f'<b class="tc-sym">{esc(s)}</b>'


def _fig(fig: go.Figure, h: int, dates: bool = False, **kw) -> go.Figure:
    charts._lay(fig, pal(), h, margin=dict(l=4, r=4, t=8, b=4), showlegend=kw.pop("showlegend", False), **kw)
    if dates:
        fig.update_xaxes(tickformat="%d/%m", hoverformat="%d/%m/%Y")      # ngày kiểu Việt Nam, không "Oct 4"
    return fig


# ── 1. Chỉ số ────────────────────────────────────────────────────────────────
@safe_block("chỉ số")
def w_indices(D: Dict) -> None:
    p, d, x = pal(), D["date"], D["day"]
    title("Chỉ số thị trường")
    t1, t2 = st.tabs(["Hôm nay", "Hiệu suất"])
    with t1:
        v = D["index"]["VNINDEX"]
        v = v[v["trade_date"] <= d].tail(60)
        if not v.empty:
            ref = v["value"].iloc[-2] if len(v) > 1 else v["value"].iloc[-1]
            c = color_for(v["value"].iloc[-1] - ref, p)
            fig = go.Figure(go.Scatter(x=v["trade_date"], y=v["value"], mode="lines", line=dict(color=c, width=1.8),
                                       fill="tozeroy", fillcolor="rgba(22,163,74,.12)" if c == p["up"] else "rgba(220,38,38,.10)",
                                       hovertemplate="%{x|%d/%m}: %{y:,.2f}<extra></extra>"))
            fig.add_hline(y=ref, line=dict(color=p["ref"], width=1, dash="dot"))
            _fig(fig, 150, dates=True)
            fig.update_yaxes(range=[v["value"].min() * .99, v["value"].max() * 1.01])
            plot(fig, "tc_vni")
        rows = []
        for code, name in INDEX_ORDER:
            h = D["index"][code]
            h = h[h["trade_date"] <= d]
            if h.empty or h["trade_date"].iloc[-1] != d:
                rows.append([name, "—", "—", "—"])
                continue
            r = h.iloc[-1]
            rows.append([f"<b>{name}</b>", f"<b>{fmt.num(r['value'])}</b>", _chg(r["change"], f"{fmt.arrow(r['change'])} {fmt.num(r['change'], 2, True)}"),
                         _chg(r["change"], fmt.pct(r["ratio_change"]))])
        table(["Chỉ số", "Điểm", "+/-", "%"], rows, left=(0,))
        tot = max(int(x["n_up"] + x["n_unch"] + x["n_down"]), 1)
        seg = [(int(x["n_down"]), p["down"]), (int(x["n_unch"]), p["ref"]), (int(x["n_up"]), p["up"])]
        bar = "".join(f'<i style="width:{n / tot * 100:.2f}%;background:{c}">{n}</i>' for n, c in seg if n)
        md(f'<div class="tc-row"><span>GTGD khớp <b>{fmt.bn(x["tv_total"], 0, False)}</b></span>'
           f'<span>NN ròng <b style="color:{color_for(x["NF_total"], p)}">{fmt.bn(x["NF_total"])}</b></span></div>'
           f'<div class="tc-breadth">{bar}</div><div class="tc-row"><span style="color:{p["down"]}">Giảm {int(x["n_down"])}</span>'
           f'<span style="color:{p["ref"]}">Đứng {int(x["n_unch"])}</span><span style="color:{p["up"]}">Tăng {int(x["n_up"])}</span></div>')
    with t2:
        rows = []
        for code, name in INDEX_ORDER:
            h = D["index"][code]
            h = h[h["trade_date"] <= d]
            if h.empty:
                continue
            r = period_returns(h.set_index("trade_date")["value"])
            rows.append([f"<b>{name}</b>"] + [_chg(r.get(k), fmt.pct(r.get(k), 1)) for k in ("1T", "1Th", "3Th", "YTD", "1N")])
        table(["Chỉ số", "1 tuần", "1 tháng", "3 tháng", "YTD", "1 năm"], rows, left=(0,))
        md(f'<div class="tc-note">Lợi suất theo giá đóng cửa chỉ số đến phiên {d:%d/%m/%Y}.</div>')


# ── 2. Top 10 cổ phiếu ───────────────────────────────────────────────────────
@safe_block("top 10 cổ phiếu")
def w_top(D: Dict) -> None:
    v = D["stock"][D["stock"]["is_valid"]].copy()
    min_tv = float(get("outlook.movers_min_tv_bn", 10)) * 1e9          # cùng bộ lọc với PDF: GTGD ≥ 10 tỷ
    liq = v[v["tv"] >= min_tv].copy()
    frac = da.session_progress(D["date"])
    if frac is not None and "vol_ratio" in liq:        # trong phiên: quy KL/TB20 về cùng thời điểm trong ngày
        liq["vol_ratio"] = liq["vol_ratio"] / frac
    title("Top 10 cổ phiếu HOSE")
    tabs = st.tabs(["Tăng giá", "Giảm giá", "GTGD", "KL đột biến"])
    picks = [liq.nlargest(10, "ret"), liq.nsmallest(10, "ret"), v.nlargest(10, "tv"),
             liq[liq["vol_ratio"] >= 2].nlargest(10, "vol_ratio") if "vol_ratio" in v else v.head(0)]
    for tab, df, extra in zip(tabs, picks, ["GTGD tỷ", "GTGD tỷ", "GTGD tỷ", "KL/TB20"]):
        with tab:
            rows = []
            for i, r in enumerate(df.itertuples(), 1):
                ex = fmt.num(r.vol_ratio, 1, False, "×") if extra == "KL/TB20" else fmt.num(r.tv / 1e9, 1)
                rows.append([str(i), _sym(r.symbol), _chg(r.ret, fmt.price(r.close)),
                             _chg(r.ret, fmt.num(r.close - r.ref, 0, True)), _chg(r.ret, fmt.pct(r.ret * 100)), ex])
            table(["#", "Mã", "Giá", "+/-", "%", extra], rows or [["", "Không có mã thỏa điều kiện", "", "", "", ""]])
    md(f'<div class="tc-note">Chỉ xét mã có GTGD ≥ {fmt.num(min_tv / 1e9, 0)} tỷ đồng (loại mã gần như không thanh khoản).</div>')


# ── 3. Nhóm dẫn dắt ──────────────────────────────────────────────────────────
def _lead_fig(df: pd.DataFrame, h: int = 300) -> go.Figure:
    p = pal()
    fig = go.Figure(go.Bar(x=df["symbol"], y=df["C"], marker_color=[color_for(c, p) for c in df["C"]],
                           text=[fmt.num(c, 2, True) for c in df["C"]], textposition="outside", cliponaxis=False,
                           hovertemplate="%{x}: %{y:+.2f} điểm<extra></extra>"))
    _fig(fig, h)
    fig.update_xaxes(tickangle=-45, type="category")
    return fig


@safe_block("nhóm dẫn dắt")
def w_leaders(D: Dict) -> None:
    lead = D["leaders"]
    title("Nhóm dẫn dắt VN-Index", "Điểm đóng góp của từng mã vào thay đổi chỉ số")
    t1, t2 = st.tabs(["Phiên đã chọn", "Cộng dồn 20 phiên"])
    with t1:
        df = pd.concat([lead[lead["side"] == "pos"].head(5), lead[lead["side"] == "neg"].head(5)]).sort_values("C", ascending=False)
        plot(_lead_fig(df), "tc_lead1")
        pos, neg = lead[lead["side"] == "pos"]["C"].sum(), lead[lead["side"] == "neg"]["C"].sum()
        md(f'<div class="tc-row"><span>Tổng đóng góp tăng <b style="color:{pal()["up"]}">{fmt.num(pos, 2, True)}</b></span>'
           f'<span>Tổng đóng góp giảm <b style="color:{pal()["down"]}">{fmt.num(neg, 2, True)}</b></span></div>')
    with t2:
        l20 = outlook.cum_leaders(D["range"], sorted(D["range"]["trade_date"].unique()), 5).sort_values("C", ascending=False)
        plot(_lead_fig(l20), "tc_lead20")
        md(f'<div class="tc-note">Tổng điểm đóng góp cộng dồn {D["range"]["trade_date"].nunique()} phiên gần nhất.</div>')


# ── 4. Khối ngoại top mua/bán ròng ───────────────────────────────────────────
@safe_block("khối ngoại")
def w_foreign_top(D: Dict) -> None:
    v = D["stock"][D["stock"]["is_valid"]]
    title("Top 10 mã khối ngoại mua/bán ròng", f"HOSE · phiên {D['date']:%d/%m/%Y} · giá trị ròng = mua − bán (tỷ đồng)")
    t1, t2, t3 = st.tabs(["Mua ròng", "Bán ròng", "Theo nhóm"])
    for tab, df in ((t1, v[v["net_flow"] > 0].nlargest(10, "net_flow")), (t2, v[v["net_flow"] < 0].nsmallest(10, "net_flow"))):
        with tab:
            rows = [[str(i), _sym(r.symbol), _chg(r.net_flow, fmt.num(r.net_flow / 1e9, 2, True)), fmt.price(r.close),
                     _chg(r.ret, fmt.pct(r.ret * 100))] for i, r in enumerate(df.itertuples(), 1)]
            table(["#", "Mã", "Ròng (tỷ)", "Giá", "Thay đổi"], rows or [["", "Không có", "", "", ""]])
    with t3:
        from src.app.components.ui import soft_chip
        from src.app.theme import ABSORB_COLORS
        from src.finance.domestic import ABSORB_LABELS
        g = D["groups"]
        uni = g[g["group_type"] == "universe"].set_index("group_name")
        sec = g[g["group_type"] == "sector"]
        sec = sec.reindex(sec["net_flow"].abs().sort_values(ascending=False).index).head(6)
        rows = []
        for nm, label in (("FTSE", "Nhóm FTSE"), ("CONTROL", "Đối chứng"), ("VN30", "VN30")):
            if nm in uni.index:
                r = uni.loc[nm]
                rows.append([f"<b>{label}</b>", _chg(r["net_flow"], fmt.num(r["net_flow"] / 1e9, 1, True)),
                             fmt.num(r["nf"], 3, True), soft_chip(ABSORB_LABELS[r["absorb_state"]], ABSORB_COLORS[r["absorb_state"]])])
        for r in sec.itertuples():
            rows.append([esc(r.group_name), _chg(r.net_flow, fmt.num(r.net_flow / 1e9, 1, True)), fmt.num(r.nf, 3, True),
                         soft_chip(ABSORB_LABELS[r.absorb_state], ABSORB_COLORS[r.absorb_state])])
        table(["Nhóm / ngành", "Ròng (tỷ)", "nf", "Ngoại – nội"], rows, left=(0, 3))
        md('<div class="tc-note">nf = ròng / GTGD. Trạng thái chỉ gán khi |nf| ≥ 5% và |giá| ≥ 0,5%.</div>')


# ── 5. Diễn biến giao dịch khối ngoại ────────────────────────────────────────
@safe_block("diễn biến khối ngoại")
def w_foreign_flow(D: Dict) -> None:
    p = pal()
    h = D["hist"].tail(int(get("windows.tc_foreign", 15)))
    title("Diễn biến giao dịch khối ngoại", "HOSE · đơn vị tỷ đồng")
    t1, t2 = st.tabs(["Mua – bán – ròng", "Lũy kế 60 phiên"])
    with t1:
        fig = go.Figure()
        fig.add_bar(x=h["trade_date"], y=h["FB_total"] / 1e9, name="Giá trị mua", marker_color="#1E3A5F")
        fig.add_bar(x=h["trade_date"], y=-h["FS_total"] / 1e9, name="Giá trị bán", marker_color=p["down"])
        fig.add_scatter(x=h["trade_date"], y=h["NF_total"] / 1e9, name="Ròng", mode="lines+markers",
                        line=dict(color="#F59E0B", width=2, shape="spline"))
        _fig(fig, 300, dates=True, barmode="relative", showlegend=True, legend=dict(orientation="h", y=-0.18, x=0))
        plot(fig, "tc_ff")
        x = D["day"]
        md(f'<div class="tc-row"><span>Mua <b>{fmt.bn(x["FB_total"], 0, False)}</b> · Bán <b>{fmt.bn(x["FS_total"], 0, False)}</b></span>'
           f'<span>Giá trị ròng phiên {D["date"]:%d/%m/%Y}: <b style="color:{color_for(x["NF_total"], p)};font-size:16px">'
           f'{fmt.bn(x["NF_total"], 2)}</b></span></div>')
    with t2:
        h = D["hist"].tail(60)
        cum = (h["NF_total"].fillna(0) / 1e9).cumsum()
        fig = go.Figure()
        fig.add_bar(x=h["trade_date"], y=h["NF_total"] / 1e9, marker_color=[color_for(v, p) for v in h["NF_total"].fillna(0)],
                    name="Ròng phiên")
        fig.add_scatter(x=h["trade_date"], y=cum, name="Lũy kế", line=dict(color="#1E3A5F", width=2), yaxis="y2")
        _fig(fig, 300, dates=True, showlegend=True, legend=dict(orientation="h", y=-0.18, x=0),
             yaxis2=dict(overlaying="y", side="right", showgrid=False))
        plot(fig, "tc_ffc")


# ── 6. Thanh khoản ───────────────────────────────────────────────────────────
@safe_block("thanh khoản")
def w_liquidity(D: Dict) -> None:
    p = pal()
    h = D["hist"].tail(40)
    title("Thanh khoản thị trường", "GTGD khớp lệnh HOSE · tỷ đồng")
    tv = h["tv_total"] / 1e9
    ma = (D["hist"]["tv_total"] / 1e9).rolling(20).mean().tail(40)
    fig = go.Figure()
    fig.add_bar(x=h["trade_date"], y=tv, marker_color=[p["up"] if r >= 0 else p["down"] for r in h["r_vni_pct"].fillna(0)],
                opacity=.75, name="GTGD")
    fig.add_scatter(x=h["trade_date"], y=ma, name="TB 20 phiên", line=dict(color="#F59E0B", width=2))
    _fig(fig, 300, dates=True, showlegend=True, legend=dict(orientation="h", y=-0.18, x=0))
    plot(fig, "tc_liq")
    last, avg = tv.iloc[-1], ma.iloc[-1]
    frac = da.session_progress(D["date"])
    if frac is not None:                     # trong phiên: GTGD mới là một phần ngày → so với TB20 cùng thời điểm
        exp = avg * frac
        md(f'<div class="tc-row"><span>Tới lúc này <b>{fmt.num(last, 0)} tỷ</b> ({fmt.num(frac * 100, 0)}% thời gian phiên)</span>'
           f'<span>So với TB20 cùng thời điểm (≈{fmt.num(exp, 0)} tỷ): '
           f'<b style="color:{color_for(last - exp, p)}">{fmt.pct((last / exp - 1) * 100, 0)}</b></span></div>')
    else:
        md(f'<div class="tc-row"><span>Phiên này <b>{fmt.num(last, 0)} tỷ</b></span>'
           f'<span>So với TB20: <b style="color:{color_for(last - avg, p)}">{fmt.pct((last / avg - 1) * 100, 0)}</b></span></div>')


# ── 7. Độ rộng ───────────────────────────────────────────────────────────────
@safe_block("độ rộng")
def w_breadth(D: Dict) -> None:
    p = pal()
    h = D["hist"].tail(40)
    tot = (h["n_up"] + h["n_unch"] + h["n_down"]).replace(0, np.nan)
    title("Độ rộng thị trường", "Tỷ lệ số mã giảm / đứng / tăng · HOSE")
    fig = go.Figure()
    for col, name, c in (("n_down", "Giảm giá", p["down"]), ("n_unch", "Đứng giá", "#FACC15"), ("n_up", "Tăng giá", p["up"])):
        fig.add_scatter(x=h["trade_date"], y=h[col] / tot * 100, name=name, stackgroup="one", mode="lines",
                        line=dict(width=0.5, color=c), fillcolor=c, hovertemplate="%{y:.0f}%<extra>" + name + "</extra>")
    _fig(fig, 300, dates=True, showlegend=True, legend=dict(orientation="h", y=-0.18, x=0))
    fig.update_yaxes(range=[0, 100], ticksuffix="%")
    plot(fig, "tc_br")
    x = D["day"]
    md(f'<div class="tc-row"><span>Tỷ lệ mã tăng phiên này <b>{fmt.num(x["pct_up"], 0)}%</b></span>'
       f'<span>TB 20 phiên <b>{fmt.num(D["hist"]["pct_up"].tail(20).mean(), 0)}%</b></span></div>')


# ── 8. Ngành ─────────────────────────────────────────────────────────────────
@safe_block("ngành")
def w_sectors(D: Dict, with_title: bool = True) -> None:
    p = pal()
    if with_title:
        title("Biến động ngành", "HOSE · lợi suất bình quân theo vốn hóa")
    dates = sorted(D["range"]["trade_date"].unique())
    tabs = st.tabs(["1 phiên", "5 phiên", "20 phiên"])
    for tab, n in zip(tabs, (1, 5, 20)):
        with tab:
            s = outlook.sector_returns(D["range"], dates[-n:]).sort_values("ret_pct")
            fig = go.Figure(go.Bar(x=s["ret_pct"], y=s["sector"], orientation="h",
                                   marker_color=[color_for(v, p) for v in s["ret_pct"]],
                                   text=[fmt.pct(v, 1) for v in s["ret_pct"]], textposition="outside", cliponaxis=False,
                                   hovertemplate="%{y}: %{x:+.2f}%<extra></extra>"))
            fig.update_traces(textfont_size=12.5)
            _fig(fig, 430)
            fig.update_yaxes(tickfont=dict(size=13))
            span = float(s["ret_pct"].abs().max() or 1) * 1.35
            fig.update_xaxes(range=[-span, span])
            plot(fig, f"tc_sec{n}")


# ── 9. Bản đồ thị trường ─────────────────────────────────────────────────────
@safe_block("bản đồ thị trường")
def w_map(D: Dict) -> None:
    title("Bản đồ thị trường HOSE", "Diện tích theo giá trị giao dịch · màu theo % thay đổi giá · rê chuột để xem khối ngoại")
    v = D["stock"][D["stock"]["is_valid"]]
    secs = ["Tất cả các ngành"] + sorted(v["sector"].dropna().unique())
    c1, _ = st.columns([1, 3])
    with c1:
        sec = st.selectbox("Ngành", secs, key="tc_map_sec", label_visibility="collapsed")
    snap = D["stock"] if sec == secs[0] else D["stock"][D["stock"]["sector"] == sec]
    fig = charts.treemap(snap, pal())
    fig.update_layout(height=520)
    plot(fig, "tc_map")


# ── 10. Độ sâu thị trường (phân phối % thay đổi giá) ─────────────────────────
DEPTH_LABELS = ["Sàn", "≤ −5%", "−5 → −3%", "−3 → −1%", "−1 → 0%", "0%", "0 → 1%", "1 → 3%", "3 → 5%", "≥ 5%", "Trần"]


def depth_counts(v: pd.DataFrame) -> List[int]:
    """Số mã theo mức thay đổi giá: sàn | ≤−5 | (−5,−3] | (−3,−1] | (−1,0) | 0 | (0,1) | [1,3) | [3,5) | ≥5 | trần."""
    r = v["ret"] * 100
    ce, fl = v["is_ceiling"].fillna(False).astype(bool), v["is_floor"].fillna(False).astype(bool)
    m = ~ce & ~fl & r.notna()
    z = r.abs() < 1e-9
    return [int(fl.sum()), int((m & (r <= -5)).sum()), int((m & (r > -5) & (r <= -3)).sum()),
            int((m & (r > -3) & (r <= -1)).sum()), int((m & (r > -1) & ~z & (r < 0)).sum()), int((m & z).sum()),
            int((m & ~z & (r > 0) & (r < 1)).sum()), int((m & (r >= 1) & (r < 3)).sum()), int((m & (r >= 3) & (r < 5)).sum()),
            int((m & (r >= 5)).sum()), int(ce.sum())]


@safe_block("độ sâu thị trường")
def w_depth(D: Dict) -> None:
    p = pal()
    v = D["stock"][D["stock"]["is_valid"]]
    title("Độ sâu thị trường", f"Số mã HOSE theo mức thay đổi giá · phiên {D['date']:%d/%m/%Y}")
    counts = depth_counts(v)
    colors = [p["floor"]] + [p["down"]] * 4 + [p["ref"]] + [p["up"]] * 4 + [p["ceiling"]]
    fig = go.Figure(go.Bar(x=DEPTH_LABELS, y=counts, marker_color=colors, text=counts, textposition="outside",
                           cliponaxis=False, hovertemplate="%{x}: %{y} mã<extra></extra>"))
    _fig(fig, 300)
    fig.update_xaxes(type="category", tickfont=dict(size=10.5), tickangle=-35)
    fig.update_yaxes(showticklabels=False, showgrid=False, range=[0, max(counts or [1]) * 1.18])
    plot(fig, "tc_depth")
    down, up = sum(counts[:5]), sum(counts[6:])
    md(f'<div class="tc-row"><span style="color:{p["down"]}">Mã giảm: <b>{down}</b></span>'
       f'<span style="color:{p["ref"]}">Đứng giá: <b>{counts[5]}</b></span>'
       f'<span style="color:{p["up"]}">Mã tăng: <b>{up}</b></span></div>')


# ── 11. Độ rộng trong phiên + nhiều phiên ────────────────────────────────────
def _intraday_hour_ticks(ts) -> List:
    """Mốc giờ cho trục trong phiên. Bỏ 11:00 và 12:00: sau khi cắt giờ nghỉ 11:30–13:00 thì 11:00 nằm
    đè lên 13:00; mốc đầu lấy từ 10:00 để nhãn giờ không đè lên nhãn 0% của trục dọc."""
    ts = pd.to_datetime(pd.Series(ts)).dropna()
    if ts.empty:
        return []
    first = (ts.iloc[0] + pd.Timedelta(minutes=1)).ceil("h")      # lùi khỏi mép trái, tránh đè nhãn 0%
    marks = pd.date_range(first, ts.iloc[-1], freq="h")
    return [m for m in marks if not 11 <= m.hour < 13]


def _stack_breadth(x, up, unch, down, h: int, dates: bool) -> go.Figure:
    p = pal()
    tot = (up + unch + down).replace(0, np.nan)
    fig = go.Figure()
    for y, name, c in ((down, "Giảm", p["down"]), (unch, "Đứng", "#FACC15"), (up, "Tăng", p["up"])):
        fig.add_scatter(x=x, y=y / tot * 100, name=name, stackgroup="one", mode="lines", line=dict(width=0.5, color=c),
                        fillcolor=c, hovertemplate="%{y:.0f}%<extra>" + name + "</extra>")
    _fig(fig, h, dates=dates, showlegend=True, legend=dict(orientation="h", y=-0.2, x=0))
    fig.update_yaxes(range=[0, 100], ticksuffix="%")
    return fig


@safe_block("độ rộng")
def w_breadth2(D: Dict) -> None:
    """Độ rộng: tab 1 diễn biến trong phiên (theo phút, từ luồng SSI), tab 2 nhiều phiên."""
    title("Độ rộng thị trường", "Tỷ lệ số mã giảm / đứng / tăng · HOSE")
    it = da.intraday_flow(D["date"])
    t1, t2 = st.tabs(["Trong phiên", "40 phiên"])
    with t1:
        if len(it) >= 10:
            fig = _stack_breadth(it["ts"], it["n_up"].astype(float), it["n_unch"].astype(float),
                                 it["n_down"].astype(float), 262, False)
            fig.update_xaxes(tickformat="%H:%M", hoverformat="%H:%M", rangebreaks=[dict(bounds=[11.5, 13], pattern="hour")])
            marks = _intraday_hour_ticks(it["ts"])
            if len(marks) >= 2:
                fig.update_xaxes(tickmode="array", tickvals=marks)
            plot(fig, "tc_br_in")
            last = it.iloc[-1]
            md(f'<div class="tc-note">Lúc {last["ts"]:%H:%M}: {int(last["n_up"])} tăng · {int(last["n_unch"])} đứng · '
               f'{int(last["n_down"])} giảm (bản tin chỉ số SSI).</div>')
        else:
            md('<div class="tc-note">Phiên này chưa có chuỗi trong phiên (chỉ có khi bộ ghi luồng SSI chạy trong giờ '
               'giao dịch). Xem tab "40 phiên".</div>')
    with t2:
        h = D["hist"].tail(40)
        plot(_stack_breadth(h["trade_date"], h["n_up"], h["n_unch"], h["n_down"], 262, True), "tc_br40")
        x = D["day"]
        md(f'<div class="tc-row"><span>Tỷ lệ mã tăng phiên này <b>{fmt.num(x["pct_up"], 0)}%</b></span>'
           f'<span>TB 20 phiên <b>{fmt.num(D["hist"]["pct_up"].tail(20).mean(), 0)}%</b></span></div>')


# ── 12. Cổ phiếu tác động tới chỉ số (xếp hạng đầy đủ, kiểu bảng điện) ─────────
def _impact_fig(df: pd.DataFrame, h: int = 380) -> go.Figure:
    p = pal()
    ret = (df["ret"] * 100) if "ret" in df else pd.Series(np.nan, index=df.index)
    lab = [f"{sym}<br>{fmt.num(c, 2, True)}" for sym, c in zip(df["symbol"], df["C"])]
    fig = go.Figure(go.Bar(x=df["symbol"], y=df["C"], marker_color=[color_for(c, p) for c in df["C"]],
                           text=lab, textposition="outside", cliponaxis=False, textfont=dict(size=12),
                           customdata=np.c_[df["C"], ret],
                           hovertemplate="<b>%{x}</b><br>Đóng góp %{customdata[0]:+.2f} điểm"
                                         "<br>Giá %{customdata[1]:+.2f}%<extra></extra>"))
    _fig(fig, h)
    # trục theo đúng khoảng giá trị thật (không đối xứng): phiên có một mã rất lớn thì các cột nhỏ vẫn nhìn thấy được
    lo, hi = min(0.0, float(df["C"].min())), max(0.0, float(df["C"].max()))
    pad = max(hi - lo, 1e-6) * 0.18
    fig.update_yaxes(range=[lo - pad, hi + pad], zeroline=True, zerolinecolor="#94A3B8", zerolinewidth=1.5,
                     title_text="điểm")
    fig.update_xaxes(type="category", showticklabels=False)
    return fig


@safe_block("cổ phiếu tác động tới chỉ số")
def w_impact(D: Dict, n: int = 10) -> None:
    p = pal()
    v = D["stock"][D["stock"]["is_valid"]]
    x = D["day"]
    title("Cổ phiếu tác động tới VN-Index",
          f"{n} mã kéo tăng và {n} mã kéo giảm mạnh nhất · điểm đóng góp vào thay đổi chỉ số")
    t1, t2 = st.tabs(["Phiên đã chọn", "Cộng dồn 20 phiên"])
    with t1:
        pos = v[v["C"] > 0].nlargest(n, "C")
        neg = v[v["C"] < 0].nsmallest(n, "C").sort_values("C", ascending=False)
        df = pd.concat([pos, neg])
        if df.empty:
            md('<div class="tc-note">Không có dữ liệu đóng góp cho phiên này.</div>')
        else:
            plot(_impact_fig(df), "tc_impact")
            md(f'<div class="tc-row"><span>Thay đổi VN-Index <b style="color:{color_for(x["dI"], p)}">'
               f'{fmt.num(x["dI"], 2, True)} điểm</b></span>'
               f'<span>{len(pos)} mã kéo tăng <b style="color:{p["up"]}">{fmt.num(pos["C"].sum(), 2, True)}</b></span>'
               f'<span>{len(neg)} mã kéo giảm <b style="color:{p["down"]}">{fmt.num(neg["C"].sum(), 2, True)}</b></span>'
               f'<span>5 mã lớn nhất tạo <b>{fmt.frac_pct(x["CR5"], 0)}</b> biến động (CR5)</span></div>')
    with t2:
        dates = sorted(D["range"]["trade_date"].unique())
        l20 = outlook.cum_leaders(D["range"], dates, n).sort_values("C", ascending=False)
        plot(_impact_fig(l20), "tc_impact20")
        md(f'<div class="tc-note">Tổng điểm đóng góp cộng dồn {len(dates)} phiên gần nhất '
           f'({pd.Timestamp(dates[0]):%d/%m} – {pd.Timestamp(dates[-1]):%d/%m}).</div>')


# ── 13. Cung – cầu khối ngoại trong phiên ────────────────────────────────────
@safe_block("khối ngoại trong phiên")
def w_foreign_intraday(D: Dict) -> None:
    p = pal()
    title("Cung – cầu khối ngoại trong phiên", f"HOSE · giá trị mua / bán lũy kế theo thời gian · phiên {D['date']:%d/%m/%Y}")
    it = da.intraday_flow(D["date"])
    it = it.dropna(subset=["fb", "fs"]) if not it.empty else it
    if len(it) < 3:
        md('<div class="tc-note">Phiên này chưa có chuỗi khối ngoại trong phiên – chuỗi ghi ~2 phút/lần khi bộ ghi '
           'luồng SSI chạy trong giờ giao dịch (từ phiên 01/12/2026).</div>')
        return
    fb, fs = it["fb"] / 1e9, it["fs"] / 1e9
    net = fb - fs
    step = net.diff().fillna(net)
    fig = go.Figure()
    fig.add_scatter(x=it["ts"], y=fb, name="Mua lũy kế", fill="tozeroy", mode="lines",
                    line=dict(color=p["up"], width=1.5), hovertemplate="%{y:,.1f} tỷ<extra>Mua</extra>")
    fig.add_scatter(x=it["ts"], y=-fs, name="Bán lũy kế", fill="tozeroy", mode="lines", customdata=fs,
                    line=dict(color=p["down"], width=1.5), hovertemplate="%{customdata:,.1f} tỷ<extra>Bán</extra>")
    fig.add_bar(x=it["ts"], y=step, name="Ròng từng lượt (~2 phút)", marker_color=[color_for(s, p) for s in step],
                opacity=.9, hovertemplate="%{y:+,.1f} tỷ<extra>Ròng trong lượt</extra>")
    fig.add_scatter(x=it["ts"], y=net, name="Ròng lũy kế", mode="lines", line=dict(color="#F59E0B", width=2.5),
                    hovertemplate="%{y:+,.1f} tỷ<extra>Ròng lũy kế</extra>")
    _fig(fig, 330, showlegend=True, legend=dict(orientation="h", y=-0.18, x=0))
    fig.update_xaxes(tickformat="%H:%M", hoverformat="%H:%M", rangebreaks=[dict(bounds=[11.5, 13], pattern="hour")])
    fig.update_yaxes(title_text="tỷ đồng", zeroline=True, zerolinecolor="#94A3B8")
    plot(fig, "tc_ff_in")
    last = it.iloc[-1]
    note = "" if bool(last.get("foreign_full")) else (" · <i>bộ ghi bật giữa phiên: giao dịch trước lúc bật chưa có, số đầy đủ "
                                                       "khi SSI công bố cuối ngày</i>")
    md(f'<div class="tc-row"><span>Lúc {last["ts"]:%H:%M}: mua <b>{fmt.num(fb.iloc[-1], 0)} tỷ</b> · bán '
       f'<b>{fmt.num(fs.iloc[-1], 0)} tỷ</b></span><span>Ròng <b style="color:{color_for(net.iloc[-1], p)}">'
       f'{fmt.num(net.iloc[-1], 1, True)} tỷ</b>{note}</span></div>')
