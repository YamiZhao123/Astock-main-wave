# -*- coding: utf-8 -*-
"""HTML 报告生成模块"""
import io
import base64

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
import glob


def setup_font():
    """按文件路径注册中文字体，规避字体名缓存问题"""
    paths = []
    for pat in ("NotoSerifCJK*.ttc", "NotoSansCJK*.ttc", "wqy*.ttc"):
        paths += glob.glob(f"/usr/share/fonts/**/{pat}", recursive=True)
    import os
    import tempfile
    sc_file = os.path.join(tempfile.gettempdir(), "mainwave_cjk_sc.ttf")
    if not os.path.exists(sc_file):
        try:
            from fontTools.ttLib import TTCollection
            for p in paths:
                coll = TTCollection(p)
                for f in coll.fonts:
                    names = [n.toUnicode() for n in f["name"].names if n.nameID == 4]
                    if any("SC" in n or "Simplified" in n for n in names):
                        # 保存简体中文面为独立字体
                        f.save(sc_file)
                        raise StopIteration
        except (ImportError, StopIteration, Exception):
            pass
    if os.path.exists(sc_file):
        try:
            fm.fontManager.addfont(sc_file)
            nm = fm.FontProperties(fname=sc_file).get_name()
            plt.rcParams["font.sans-serif"] = [nm]
            plt.rcParams["axes.unicode_minus"] = False
            return nm
        except Exception:
            pass
    for p in paths:
        try:
            fm.fontManager.addfont(p)
            nm = fm.FontProperties(fname=p).get_name()
            plt.rcParams["font.sans-serif"] = [nm]
            plt.rcParams["axes.unicode_minus"] = False
            return nm
        except Exception:
            continue
    return None


MODE_LABEL = {"main_wave": "主升浪", "ma5": "沿5日线趋势上涨"}

CSS = """
body{font-family:-apple-system,'Microsoft YaHei',sans-serif;margin:0;background:#f5f6f8;color:#1f2937}
.wrap{max-width:1080px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:0 0 4px}.sub{color:#6b7280;font-size:13px;margin-bottom:18px}
.card{background:#fff;border-radius:10px;padding:18px 20px;margin-bottom:18px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
h2{font-size:17px;margin:0 0 10px;border-left:4px solid #2563eb;padding-left:8px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:6px 8px;border-bottom:1px solid #eee;text-align:center}
th{background:#f0f4ff;color:#374151}tr:hover{background:#fafbff}
.up{color:#dc2626}.dn{color:#16a34a}
.figs{display:flex;flex-wrap:wrap;gap:10px}figure{margin:0;width:31%}
figure img{width:100%;border:1px solid #eee;border-radius:6px}
figcaption{font-size:11px;color:#6b7280;text-align:center;margin-top:3px}
.stat{display:flex;gap:14px;margin-bottom:14px}.stat div{background:#eef2ff;padding:10px 16px;border-radius:8px;text-align:center}
.stat b{font-size:20px;color:#4338ca;display:block}
.note{font-size:12px;color:#6b7280;line-height:1.7}
"""


def _fig_b64(title, a):
    fig, ax = plt.subplots(figsize=(5.2, 2.8))
    ax.plot(range(len(a["close_series"])), a["close_series"],
            label="收盘价", color="#2563eb", lw=1.4)
    ax.plot(range(len(a["ma5_series"])), a["ma5_series"],
            label="MA5", color="#f59e0b", lw=1.4, ls="--")
    ax.plot(range(len(a["ma20_series"])), a["ma20_series"],
            label="MA20", color="#10b981", lw=1.4, ls=":")
    ax.set_title(title, fontsize=10)
    ax.legend(fontsize=7, loc="upper left")
    ax.tick_params(labelsize=6)
    ax.grid(alpha=0.25)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=90, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def _row(code, nm, a):
    def cls(v):
        return "up" if v >= 0 else "dn"
    return (f"<tr><td>{nm}</td><td>{code}</td><td>{a['close']}</td>"
            f"<td class='{cls(a['day_chg'])}'>{a['day_chg']:+.2f}%</td>"
            f"<td class='{cls(a['slope5'])}'>{a['slope5']:+.2f}%</td>"
            f"<td>{a['slope20']:+.2f}%</td><td>{a['above5']}/5</td>"
            f"<td>{a['vol_ratio']:.2f}</td><td>{a['near_high']:.1f}</td>"
            f"<td><b>{a['score']}</b></td></tr>")


def _table(lst, limit):
    head = ("<table><tr><th>名称</th><th>代码</th><th>最新收</th><th>当日</th>"
            "<th>MA5斜率</th><th>MA20斜率</th><th>线上天数</th>"
            "<th>量比</th><th>距20日高</th><th>强度</th></tr>")
    return head + "".join(_row(c, n, a) for c, n, a in lst[:limit]) + "</table>"


def _row_b(code, nm, info):
    return (f"<tr><td>{nm}</td><td>{code}</td><td>{info['close']}</td>"
            f"<td>+{info['chg']}%</td><td>{info['fib']}</td>"
            f"<td>{info['fib_dev']}%</td><td>{info['box20']}%</td>"
            f"<td>{info['vol_burst']}x</td>"
            f"<td><b>{info['score']}</b></td></tr>")


def _row_c(code, nm, info):
    return (f"<tr><td>{nm}</td><td>{code}</td><td>{info['close']}</td>"
            f"<td>{info['chg_today']}%</td><td>+{info['rally']}%</td>"
            f"<td>{info['cum_drop']}%</td><td>{info['close_dev']}%</td>"
            f"<td>{info['vol_ratio']}</td><td>{info['limit_days']}板</td>"
            f"<td><b>{info['score']}</b></td></tr>")


def render(result, out_path, cfg=None, top_board=20, top_stock=60, fig_n=4):
    """生成 HTML 报告"""
    mode = result["meta"]["mode"]
    label = MODE_LABEL.get(mode, mode)
    ind, gn, stk = result["industry"], result["concept"], result["stocks"]
    stk_b = result.get("stocks_b", [])
    stk_c = result.get("stocks_c", [])
    meta = result["meta"]

    # 补充评分字段
    from . import strategy as st
    for lst in (ind, gn, stk):
        for item in lst:
            item[2]["score"] = st.score_of(item[2], cfg, mode)

    def figs(lst, n, key):
        parts = []
        for i, (code, nm, a) in enumerate(lst[:n]):
            b64 = _fig_b64(f"{nm}({code})", a)
            parts.append(f"<figure><img src='data:image/png;base64,{b64}'/>"
                         f"<figcaption>{nm}({code})</figcaption></figure>")
        return "".join(parts)

    th = meta.get("stock_threshold", "-")
    ri = meta.get("regime_info", {})
    regime_text = (f"大盘环境：<b>{meta.get('regime','-')}</b>（{ri.get('date','')} "
                   f"上证 {ri.get('index','-')}，MA20斜率 {ri.get('slope20','-')}%，"
                   f"近20日 {ri.get('ret20','-')}%）" if ri.get("index") else
                   f"大盘环境：<b>{meta.get('regime','-')}</b>")
    c = cfg
    cfg_text = (f"区间：斜率{c.slopes} 量比{c.vol} 距新高{c.near_high} "
                f"MA5乖离{c.dev5} MA20乖离{c.dev20}；"
                f"权重：{', '.join(f'{k}={v}' for k,v in c.weights.items())}；"
                f"入选线={c.entry_score}" if c else meta.get("config", ""))
    html = f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>{label}扫描报告</title><style>{CSS}</style></head><body><div class="wrap">
<h1>{label} · 三模式扫描报告</h1>
<div class="sub">生成时间 {meta.get('finished_at','')} ｜ 数据源：同花顺 / 腾讯财经 ｜ 模式：{meta.get('patterns', mode)} ｜ 模式A=主升浪 B=斐波那契二浪 C=快速洗盘</div>

<div class="card"><div class="stat">
<div><b>{len(ind)}</b>行业板块 / {meta.get('industry_total','-')}</div>
<div><b>{len(gn)}</b>概念板块 / {meta.get('concept_total','-')}</div>
<div><b>{len(stk)}</b>A·主升浪 / {meta.get('stock_cands','-')}</div>
<div><b>{len(stk_b)}</b>B·斐波那契二浪</div>
<div><b>{len(stk_c)}</b>C·快速洗盘</div>
</div>
<div class="note">{regime_text}<br>
<b>自适应配置：</b>{cfg_text}<br>
<b>模式A判定：</b>各维度按区间(下限/理想/上限)连续评分，加权总分≥入选线且站上MA20；
量比区间随<b>流通市值</b>联动（小盘要求更高放量、大盘放量权重更高），地量蓄势与MACD零上金叉额外加分。<br>
<b>模式B判定：</b>前期大涨&gt;30% → 回踩0.618支撑(±4%) → 箱体震荡(20日振幅&lt;8%) → 放量2倍突破收阳&gt;4%。<br>
<b>模式C判定：</b>前期大涨(含连板) → 急跌(2日&gt;12%或单日跌停级或连板后3日&gt;10%) → 盘中踩10日线、收盘不深破 → MA20向上。观察买点，建议观察3-5日。</div></div>

<div class="card"><h2>一、行业板块 Top {min(top_board, len(ind))}</h2>
{_table(ind, top_board)}<div class="figs">{figs(ind, fig_n, 'ind')}</div></div>

<div class="card"><h2>二、概念板块 Top {min(top_board, len(gn))}</h2>
{_table(gn, top_board)}<div class="figs">{figs(gn, fig_n, 'gn')}</div></div>

<div class="card"><h2>三、模式A · 主升浪个股 Top {min(top_stock, len(stk))}</h2>
{_table(stk, top_stock)}<div class="figs">{figs(stk, fig_n, 'st')}</div></div>"""

    if stk_b:
        tb = ("<table><tr><th>名称</th><th>代码</th><th>最新收</th><th>当日</th>"
              "<th>0.618支撑</th><th>支撑偏差</th><th>箱体振幅20日</th>"
              "<th>放量倍数</th><th>形态分</th></tr>")
        tb += "".join(_row_b(c, n, i) for c, n, i in stk_b[:top_stock]) + "</table>"
        html += f'<div class="card"><h2>四、模式B · 斐波那契二浪（0.618回踩放量突破） ({len(stk_b)})</h2>{tb}</div>'

    if stk_c:
        tc = ("<table><tr><th>名称</th><th>代码</th><th>最新收</th><th>当日</th>"
              "<th>前期涨幅</th><th>急跌幅度</th><th>收盘距MA10</th>"
              "<th>量比</th><th>连板数</th><th>形态分</th></tr>")
        tc += "".join(_row_c(c, n, i) for c, n, i in stk_c[:top_stock]) + "</table>"
        html += f'<div class="card"><h2>五、模式C · 快速洗盘（踩10日线观察买点） ({len(stk_c)})</h2>{tc}</div>'

    html += """
<div class="card"><div class="note"><b>声明：</b>本报告为基于量价的技术面趋势筛选，不构成任何投资建议。
模式B/C 为形态买点提示（尤其模式C属逆势接刀，风险极高，须配合观察3-5日与止损线）。
行情数据来自公开接口，可能存在延迟或缺失，个别标的因接口限流可能未纳入，请以交易软件为准。
名单可能含 *ST 等风险警示标的，波动与退市风险极高，勿直接作为交易依据。</div></div>
</div></body></html>"""

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path
