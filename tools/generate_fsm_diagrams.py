"""Generate static industrial-style FSM diagrams (SVG) from the CLB design baseline.

Uses only the Python standard library and verifies the engineering diagram
against the authoritative service graph in tools/topology.py.
"""

from __future__ import annotations

import html
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import topology  # noqa: E402

# User-specified 5-color industrial hardware palette (+ light plotting tints derived from #C2C9BB)
LIME = "#D1F514"       # Primary neon highlight (always pair with DARK ink when used as fill)
ORANGE = "#FF5C00"     # Strong visual accent (latches, gates, human review, alerts, pending review)
CHASSIS = "#C2C9BB"    # Device chassis surface
CANVAS = "#E6EAE1"     # Recessed light tint of #C2C9BB for plotting fields
CARD_BG = "#F4F6F1"    # High-contrast light card surface
DARK = "#212320"       # Matte charcoal / dark bezel / primary text
DARK_DEEP = "#171916"  # Deep recessed header strip
OLIVE = "#62685C"      # Technical secondary text, dot-grid, dashed wires
ORANGE_TINT = "#FFEFE6"
LIME_TINT = "#F1F8CC"
WHITE = "#FFFFFF"

FONT_SANS = "'Microsoft YaHei','PingFang SC','Segoe UI',sans-serif"
FONT_MONO = "'Cascadia Mono','Consolas','SFMono-Regular',monospace"


def esc(s: str) -> str:
    return html.escape(str(s), quote=True)


def text_width(text: str, font_size: float, mono: bool = False) -> float:
    """Approximate rendered width for mixed CJK/ASCII strings (tuned for Microsoft YaHei & Cascadia Mono)."""
    w = 0.0
    for ch in text:
        if ord(ch) > 127:
            w += font_size * 1.04
        elif mono:
            w += font_size * 0.65
        elif ch in "il.,:;|!/'` ":
            w += font_size * 0.36
        elif ch.isupper() or ch in "MW@#%&":
            w += font_size * 0.70
        else:
            w += font_size * 0.58
    return w


def ortho_path(points: list[tuple[float, float]], r: float = 8.0) -> str:
    """Build a clean rounded orthogonal SVG path."""
    if len(points) < 2:
        return ""
    pts = [points[0]]
    for p in points[1:]:
        if p != pts[-1]:
            pts.append(p)
    if len(pts) == 2:
        return f"M{pts[0][0]:.1f} {pts[0][1]:.1f}L{pts[1][0]:.1f} {pts[1][1]:.1f}"
    d = [f"M{pts[0][0]:.1f} {pts[0][1]:.1f}"]
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        v1 = (p1[0] - p0[0], p1[1] - p0[1])
        v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1 = (v1[0] ** 2 + v1[1] ** 2) ** 0.5
        l2 = (v2[0] ** 2 + v2[1] ** 2) ** 0.5
        rr = min(r, l1 * 0.45, l2 * 0.45)
        if rr < 1.0:
            d.append(f"L{p1[0]:.1f} {p1[1]:.1f}")
            continue
        u1 = (v1[0] / l1, v1[1] / l1)
        u2 = (v2[0] / l2, v2[1] / l2)
        a = (p1[0] - u1[0] * rr, p1[1] - u1[1] * rr)
        b = (p1[0] + u2[0] * rr, p1[1] + u2[1] * rr)
        d.append(f"L{a[0]:.1f} {a[1]:.1f}Q{p1[0]:.1f} {p1[1]:.1f} {b[0]:.1f} {b[1]:.1f}")
    d.append(f"L{pts[-1][0]:.1f} {pts[-1][1]:.1f}")
    return "".join(d)


class SVG:
    def __init__(self, width: int, height: int, title: str, desc: str) -> None:
        self.w = width
        self.h = height
        self.title = title
        self.desc = desc
        self.defs: list[str] = []
        self.body: list[str] = []
        self.overlay: list[str] = []
        self._init_defs()

    def _init_defs(self) -> None:
        self.defs.append(
            f'<pattern id="dotgrid" width="20" height="20" patternUnits="userSpaceOnUse">'
            f'<circle cx="10" cy="10" r="1.05" fill="{OLIVE}" opacity="0.28"/></pattern>'
        )
        for name, color in [("dark", DARK), ("orange", ORANGE), ("olive", OLIVE), ("lime", DARK)]:
            self.defs.append(
                f'<marker id="arr-{name}" viewBox="0 0 10 10" refX="8.6" refY="5" '
                f'markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
                f'<path d="M1 1.4L9 5L1 8.6L2.8 5Z" fill="{color}"/></marker>'
            )
        self.defs.append(
            f'<filter id="softshadow" x="-5%" y="-5%" width="110%" height="115%">'
            f'<feDropShadow dx="0" dy="2" stdDeviation="2.2" flood-color="{DARK}" flood-opacity="0.14"/></filter>'
        )

    def add(self, s: str, overlay: bool = False) -> None:
        (self.overlay if overlay else self.body).append(s)

    def frame(self, title: str, subtitle: str, serial: str, badge_text: str, footer_h: int = 68) -> None:
        # Outer chassis
        self.add(f'<rect x="0" y="0" width="{self.w}" height="{self.h}" fill="{CHASSIS}"/>')
        # Outer hairline bezel
        self.add(f'<rect x="0.75" y="0.75" width="{self.w-1.5}" height="{self.h-1.5}" fill="none" stroke="{DARK}" stroke-width="1.5"/>')
        # Header bar
        self.add(f'<rect x="0" y="0" width="{self.w}" height="88" fill="{DARK}"/>')
        self.add(f'<rect x="0" y="85" width="{self.w}" height="3" fill="{LIME}"/>')
        # Corner mounting rivets on chassis
        for rx, ry in [(12, 98), (self.w - 12, 98), (12, self.h - footer_h - 10), (self.w - 12, self.h - footer_h - 10)]:
            self.add(f'<circle cx="{rx}" cy="{ry}" r="3.5" fill="{OLIVE}" stroke="{DARK}" stroke-width="1"/>')
        # Title accent + text
        self.add(f'<rect x="28" y="21" width="8" height="46" rx="2" fill="{LIME}"/>')
        self.add(
            f'<text x="48" y="47" font-family="{FONT_SANS}" font-size="27" font-weight="700" '
            f'fill="{WHITE}" letter-spacing="0.4">{esc(title)}</text>'
        )
        tw = text_width(title, 27)
        bx = 48 + tw + 22
        bw = max(112, text_width(badge_text, 12.5) + 26)
        self.add(f'<rect x="{bx:.0f}" y="26" width="{bw:.0f}" height="26" rx="4" fill="{ORANGE}"/>')
        self.add(
            f'<text x="{bx + bw/2:.1f}" y="43.5" font-family="{FONT_SANS}" font-size="12.5" font-weight="700" '
            f'fill="{WHITE}" text-anchor="middle" letter-spacing="0.5">{esc(badge_text)}</text>'
        )
        self.add(
            f'<text x="48" y="72" font-family="{FONT_SANS}" font-size="13.5" fill="{CHASSIS}">{esc(subtitle)}</text>'
        )
        # Right serial module
        sw = max(240, text_width(serial, 13, mono=True) + 72)
        sx = self.w - 28 - sw
        self.add(f'<rect x="{sx:.0f}" y="22" width="{sw:.0f}" height="44" rx="5" fill="{DARK_DEEP}" stroke="{OLIVE}" stroke-width="1.2"/>')
        self.add(f'<circle cx="{sx+18:.0f}" cy="44" r="5" fill="{LIME}"/>')
        self.add(f'<circle cx="{sx+34:.0f}" cy="44" r="5" fill="{ORANGE}"/>')
        self.add(
            f'<text x="{sx+50:.0f}" y="48.5" font-family="{FONT_MONO}" font-size="13" font-weight="700" '
            f'fill="{LIME}" letter-spacing="0.6">{esc(serial)}</text>'
        )
        # Recessed plotting canvas
        cy = 104
        ch = self.h - footer_h - cy - 14
        self.add(f'<rect x="24" y="{cy}" width="{self.w-48}" height="{ch}" rx="6" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1.4"/>')
        self.add(f'<rect x="24" y="{cy}" width="{self.w-48}" height="{ch}" rx="6" fill="url(#dotgrid)"/>')
        # Footer bar
        fy = self.h - footer_h
        self.add(f'<rect x="0" y="{fy}" width="{self.w}" height="{footer_h}" fill="{DARK}"/>')
        self.add(f'<rect x="0" y="{fy}" width="{self.w}" height="2" fill="{OLIVE}"/>')

    def panel(self, x: float, y: float, w: float, h: float, idx: str, title: str, tag: str = "", tag_color: str = ORANGE, body_fill: str = CARD_BG) -> None:
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{body_fill}" stroke="{DARK}" stroke-width="1.8" filter="url(#softshadow)"/>')
        self.add(f'<path d="M{x} {y+6}Q{x} {y} {x+6} {y}H{x+w-6}Q{x+w} {y} {x+w} {y+6}V{y+44}H{x}Z" fill="{DARK}"/>')
        # Index pill
        pw = max(34, text_width(idx, 13) + 16)
        self.add(f'<rect x="{x+12}" y="{y+10}" width="{pw:.0f}" height="24" rx="3" fill="{LIME}"/>')
        self.add(f'<text x="{x+12+pw/2:.1f}" y="{y+26.5}" font-family="{FONT_MONO}" font-size="13" font-weight="700" fill="{DARK}" text-anchor="middle">{esc(idx)}</text>')
        self.add(f'<text x="{x+20+pw:.1f}" y="{y+27.5}" font-family="{FONT_SANS}" font-size="16" font-weight="700" fill="{WHITE}">{esc(title)}</text>')
        if tag:
            tw = text_width(tag, 10.8, mono=True) + 20
            tx = x + w - 12 - tw
            tfill = tag_color
            tink = DARK if tag_color == LIME else WHITE
            self.add(f'<rect x="{tx:.1f}" y="{y+12}" width="{tw:.1f}" height="20" rx="3" fill="{tfill}"/>')
            self.add(f'<text x="{tx+tw/2:.1f}" y="{y+25.8}" font-family="{FONT_MONO}" font-size="10.5" font-weight="700" fill="{tink}" text-anchor="middle">{esc(tag)}</text>')

    def start_beacon(self, cx: float, cy: float, label: str = "", label_dx: float = 18, label_dy: float = 5, anchor: str = "start") -> None:
        self.add(f'<circle cx="{cx}" cy="{cy}" r="11" fill="{LIME}" stroke="{DARK}" stroke-width="2"/>')
        self.add(f'<circle cx="{cx}" cy="{cy}" r="5" fill="{DARK}"/>')
        if label:
            self.add(
                f'<text x="{cx+label_dx}" y="{cy+label_dy}" font-family="{FONT_SANS}" font-size="12" '
                f'font-weight="700" fill="{DARK}" text-anchor="{anchor}">{esc(label)}</text>'
            )

    def node(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        title: str,
        lines: list[str],
        kind: str = "normal",
        badge: str = "",
        badge_pos: str = "right",
        code_id: str = "",
        title_size: float = 14.5,
        sub_size: float = 11.2,
    ) -> None:
        """Draw an FSM state card with distinct industrial styling."""
        if kind == "key":
            fill, stroke, sw, title_c, sub_c = DARK, DARK, 2.0, WHITE, CHASSIS
            accent = LIME
        elif kind == "key_stable":
            fill, stroke, sw, title_c, sub_c = DARK, DARK, 2.2, WHITE, CHASSIS
            accent = LIME
        elif kind == "gate" or kind == "human":
            fill, stroke, sw, title_c, sub_c = WHITE, ORANGE, 2.2, DARK, OLIVE
            accent = ORANGE
        elif kind == "alert":
            fill, stroke, sw, title_c, sub_c = ORANGE_TINT, ORANGE, 2.2, DARK, OLIVE
            accent = ORANGE
        elif kind == "stable":
            fill, stroke, sw, title_c, sub_c = WHITE, DARK, 2.2, DARK, OLIVE
            accent = LIME
        elif kind == "dashed":
            fill, stroke, sw, title_c, sub_c = CARD_BG, OLIVE, 1.8, DARK, OLIVE
            accent = OLIVE
        else:
            fill, stroke, sw, title_c, sub_c = WHITE, DARK, 1.6, DARK, OLIVE
            accent = CHASSIS

        dash = ' stroke-dasharray="6 4"' if kind == "dashed" else ""
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{dash}/>')
        if kind in ("key_stable", "stable", "alert_double"):
            inset_c = LIME if kind == "key_stable" else (ORANGE if kind == "alert_double" else DARK)
            self.add(f'<rect x="{x+4}" y="{y+4}" width="{w-8}" height="{h-8}" rx="3" fill="none" stroke="{inset_c}" stroke-width="1.3"/>')
        # Top / left accent bar
        if kind in ("key", "key_stable"):
            self.add(f'<rect x="{x}" y="{y+10}" width="5" height="{h-20}" rx="1.5" fill="{accent}"/>')
        elif kind in ("gate", "human", "alert"):
            self.add(f'<path d="M{x} {y+5}Q{x} {y} {x+5} {y}H{x+w-5}Q{x+w} {y} {x+w} {y+5}V{y+6}H{x}Z" fill="{ORANGE}"/>')
        elif kind == "stable":
            self.add(f'<circle cx="{x+w-16}" cy="{y+18}" r="5" fill="{LIME}" stroke="{DARK}" stroke-width="1.3"/>')
        if kind == "key_stable":
            self.add(f'<circle cx="{x+w-18}" cy="{y+19}" r="5" fill="{LIME}"/>')

        # Top micro header (code_id / badge)
        has_top = bool(code_id or badge)
        if code_id:
            cid_c = LIME if kind in ("key", "key_stable") else OLIVE
            self.add(
                f'<text x="{x+13}" y="{y+20}" font-family="{FONT_MONO}" font-size="10.8" font-weight="700" '
                f'fill="{cid_c}">{esc(code_id)}</text>'
            )
        if badge:
            bfill = ORANGE if badge in ("GATE", "HUMAN", "HTTP", "HTTP 202", "HTTP POST", "HTTP GET", "MANUAL", "PENDING", "ALERT", "TERM", "待评审") else (LIME if kind in ("key", "key_stable", "normal") and badge in ("KEY", "ACTIVE", "IDEMPOTENT", "LED") else OLIVE)
            bink = DARK if bfill == LIME else WHITE
            bw = text_width(badge, 9.8) + 14
            bx = x + w - 11 - bw if badge_pos == "right" else x + 11
            by = y + 9 if kind not in ("gate", "human", "alert") else y + 10
            if kind in ("stable", "key_stable"):
                bx -= 16
            self.add(f'<rect x="{bx:.1f}" y="{by}" width="{bw:.1f}" height="16.5" rx="2.5" fill="{bfill}"/>')
            self.add(
                f'<text x="{bx+bw/2:.1f}" y="{by+12}" font-family="{FONT_MONO}" font-size="9.6" font-weight="700" '
                f'fill="{bink}" text-anchor="middle">{esc(badge)}</text>'
            )

        # Title and detail lines vertically balanced
        tx = x + (15 if kind in ("key", "key_stable") else 13)
        block_h = title_size + len(lines) * (sub_size + 5)
        if has_top:
            top_pad = 28 if kind in ("gate", "human", "alert") else 25
            start_y = y + top_pad + max(0.0, (h - top_pad - block_h) / 2.0) + title_size * 0.78
        else:
            start_y = y + (h - block_h) / 2.0 + title_size * 0.85
        self.add(
            f'<text x="{tx}" y="{start_y:.1f}" font-family="{FONT_SANS}" font-size="{title_size}" '
            f'font-weight="700" fill="{title_c}">{esc(title)}</text>'
        )
        ly = start_y + sub_size + 6
        for i, line in enumerate(lines):
            is_mono = line.startswith("`") and line.endswith("`")
            txt = line[1:-1] if is_mono else line
            fam = FONT_MONO if is_mono else FONT_SANS
            col = LIME if (is_mono and kind in ("key", "key_stable")) else sub_c
            self.add(
                f'<text x="{tx}" y="{ly:.1f}" font-family="{fam}" font-size="{sub_size}" '
                f'fill="{col}">{esc(txt)}</text>'
            )
            ly += sub_size + 5

    def pill(self, cx: float, cy: float, text: str, fg: str = DARK, bg: str = CARD_BG, border: str = DARK, size: float = 10.6, mono: bool = False, overlay: bool = True) -> None:
        fam = FONT_MONO if mono else FONT_SANS
        w = text_width(text, size, mono=mono) + 18
        h = size + 9.0
        self.add(f'<rect x="{cx-w/2:.1f}" y="{cy-h/2:.1f}" width="{w:.1f}" height="{h:.1f}" rx="3.5" fill="{bg}" stroke="{border}" stroke-width="1.15"/>', overlay=overlay)
        self.add(
            f'<text x="{cx:.1f}" y="{cy+size*0.35:.1f}" font-family="{fam}" font-size="{size}" '
            f'font-weight="700" fill="{fg}" text-anchor="middle">{esc(text)}</text>',
            overlay=overlay,
        )

    def edge(
        self,
        points: list[tuple[float, float]],
        color: str = DARK,
        dashed: bool = False,
        width: float = 1.9,
        arrow: bool = True,
        marker: str | None = None,
        r: float = 8.0,
        opacity: float = 1.0,
    ) -> None:
        m = marker or ("orange" if color == ORANGE else ("olive" if color == OLIVE else "dark"))
        d = ortho_path(points, r=r)
        dash = ' stroke-dasharray="6 4"' if dashed else ""
        mk = f' marker-end="url(#arr-{m})"' if arrow else ""
        op = f' opacity="{opacity:.2f}"' if opacity < 1.0 else ""
        self.add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round" stroke-linecap="round"{dash}{mk}{op}/>')

    def legend_item_swatch(self, x: float, cy: float, kind: str, label: str) -> float:
        if kind == "start":
            self.add(f'<circle cx="{x+8}" cy="{cy}" r="7.5" fill="{LIME}" stroke="{DARK}" stroke-width="1.6"/>')
            self.add(f'<circle cx="{x+8}" cy="{cy}" r="3.2" fill="{DARK}"/>')
        elif kind == "normal":
            self.add(f'<rect x="{x}" y="{cy-8}" width="20" height="16" rx="3" fill="{WHITE}" stroke="{DARK}" stroke-width="1.5"/>')
        elif kind == "key":
            self.add(f'<rect x="{x}" y="{cy-8}" width="20" height="16" rx="3" fill="{DARK}" stroke="{LIME}" stroke-width="1.4"/>')
            self.add(f'<rect x="{x}" y="{cy-5}" width="4" height="10" rx="1" fill="{LIME}"/>')
        elif kind == "gate":
            self.add(f'<rect x="{x}" y="{cy-8}" width="20" height="16" rx="3" fill="{WHITE}" stroke="{ORANGE}" stroke-width="1.6"/>')
            self.add(f'<rect x="{x}" y="{cy-8}" width="20" height="5" rx="1.5" fill="{ORANGE}"/>')
        elif kind == "stable":
            self.add(f'<rect x="{x}" y="{cy-8}" width="20" height="16" rx="3" fill="{WHITE}" stroke="{DARK}" stroke-width="1.6"/>')
            self.add(f'<rect x="{x+3}" y="{cy-5}" width="14" height="10" rx="2" fill="none" stroke="{DARK}" stroke-width="1.1"/>')
        elif kind == "solid":
            self.add(f'<line x1="{x}" y1="{cy}" x2="{x+24}" y2="{cy}" stroke="{DARK}" stroke-width="2" marker-end="url(#arr-dark)"/>')
            x += 4
        elif kind == "dash":
            self.add(f'<line x1="{x}" y1="{cy}" x2="{x+24}" y2="{cy}" stroke="{OLIVE}" stroke-width="1.9" stroke-dasharray="5 3" marker-end="url(#arr-olive)"/>')
            x += 4
        elif kind == "orange_dash":
            self.add(f'<line x1="{x}" y1="{cy}" x2="{x+24}" y2="{cy}" stroke="{ORANGE}" stroke-width="1.9" stroke-dasharray="5 3" marker-end="url(#arr-orange)"/>')
            x += 4
        elif kind == "pending":
            self.add(f'<rect x="{x}" y="{cy-7.5}" width="20" height="15" rx="3" fill="{ORANGE}"/>')
            self.add(f'<text x="{x+10}" y="{cy+3.5}" font-family="{FONT_SANS}" font-size="9" font-weight="700" fill="{WHITE}" text-anchor="middle">?</text>')
        self.add(f'<text x="{x+28}" y="{cy+4.5}" font-family="{FONT_SANS}" font-size="12.5" fill="{CHASSIS}">{esc(label)}</text>')
        return x + 28 + text_width(label, 12.5) + 22

    def render(self) -> str:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
            f'viewBox="0 0 {self.w} {self.h}" role="img" aria-labelledby="t d">\n'
            f'<title id="t">{esc(self.title)}</title>\n'
            f'<desc id="d">{esc(self.desc)}</desc>\n'
            f'<defs>{"".join(self.defs)}</defs>\n'
            + "\n".join(self.body)
            + "\n"
            + "\n".join(self.overlay)
            + "\n</svg>\n"
        )


def build_overview_fsm() -> str:
    s = SVG(
        1920,
        1140,
        "CLB 全链路业务拓扑 · 有限状态机视图（汇报与评审版）",
        "展示 01 收件与入库、02 提炼与成卡、03 校验与复核、04 索引与使用的主链状态、人工节点和三大跨阶段回路。",
    )
    s.frame(
        "CLB 全链路业务拓扑 · 有限状态机视图",
        "01–04 主流程、人工处理节点与三条跨阶段路径：失败重试、局部修复、换版与撤稿",
        "CLB // FSM-01 OVERVIEW",
        "汇报与评审版",
    )

    # 4 stage panels
    sx = [49, 513, 977, 1441]
    sw = 430
    py, ph = 122, 646
    s.panel(sx[0], py, sw, ph, "01", "收件与入库", "HTTP + WORKER", ORANGE)
    s.panel(sx[1], py, sw, ph, "02", "提炼与成卡", "MINERU + LLM", OLIVE)
    s.panel(sx[2], py, sw, ph, "03", "校验与复核", "VERIFY + HUMAN", ORANGE)
    s.panel(sx[3], py, sw, ph, "04", "索引与使用", "ENGLISH INDEX", LIME)

    # Stage 01 nodes (cx=264)
    s.start_beacon(212, 198, "PDF 投递", label_dx=-18, label_dy=4.5, anchor="end")
    s.edge([(223, 198), (264, 198), (264, 224)], DARK)
    s.node(84, 224, 360, 78, "上传校验与暂存", ["魔数 · 大小 · SHA-256 · 创建 intake", "异步入队后立即返回受理结果"], badge="HTTP 202", code_id="POST /api/v1/intakes")
    s.edge([(264, 302), (264, 344)], DARK)
    s.pill(264, 323, "异步预解析", bg=CANVAS, border=DARK, size=10)
    s.node(84, 344, 360, 86, "预解析与元数据门禁", ["XMP/Info/首页 · 缺 DOI 仍可继续", "title · kind · year 三项必填"], kind="gate", badge="GATE", code_id="metadata_service")
    s.edge([(264, 430), (264, 476)], DARK)
    s.pill(264, 453, "metadata_status='ok'", bg=LIME_TINT, border=DARK, size=10, mono=True)
    s.node(84, 476, 360, 94, "判重与文献归档", ["哈希 → 强标识 → 显式版本关系", "项目关联族根 · stage → archived"], kind="key", badge="KEY", code_id="paper_service")
    s.node(84, 622, 360, 88, "人工改判 needs_review", ["仅弱线索命中，不进 failures", "按人工结论直接归档，不再自动判重"], kind="human", badge="HUMAN", code_id="POST .../decision")
    # needs_review loop
    s.edge([(126, 570), (126, 622)], ORANGE, dashed=True)
    s.pill(160, 596, "弱线索命中", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.8)
    s.edge([(402, 622), (402, 570)], DARK, dashed=True)
    s.pill(368, 596, "改判落库", fg=DARK, bg=CARD_BG, border=DARK, size=9.8)
    # stage 01 footer note
    s.add(f'<rect x="69" y="726" width="390" height="28" rx="4" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1"/>')
    s.add(f'<circle cx="84" cy="740" r="4" fill="{ORANGE}"/>')
    s.add(f'<text x="95" y="744" font-family="{FONT_SANS}" font-size="11" fill="{DARK}">门禁未过 → 失败重试总线  |  换版/撤稿 → 01→04 总线</text>')

    # Stage 02 nodes (cx=728)
    s.node(548, 224, 360, 90, "MinerU 全文提取", ["正文 · 版式 · 图表 + 原序作者关键词", "仅处理未撤稿完整归档当前版"], badge="WORKER", code_id="stage → extracted")
    s.node(548, 376, 360, 108, "英文主卡与证据锚点", ["schema=2 固定五节 · 每非空段须有锚点", "保存不可变 anchors.source_text 证据", "stage → carded · 提交后交 03 核验"], kind="key", badge="KEY", code_id="persist_card()")
    s.edge([(728, 314), (728, 376)], DARK)
    s.pill(728, 345, "text_file_id + layout", bg=CANVAS, border=DARK, size=10, mono=True)
    s.node(548, 558, 360, 104, "旧卡失效通知", ["卡片被替代或来源提取过期", "只停用失效版本，不重新计算向量", "旧版中文视图同时失效"], kind="dashed", badge="ASYNC", code_id="card_invalidated")
    s.edge([(728, 484), (728, 558)], OLIVE, dashed=True)
    s.pill(728, 521, "若有旧卡失效", fg=OLIVE, bg=CARD_BG, border=OLIVE, size=10)
    # Batch repair task persistence strip in Stage 02
    s.add(f'<rect x="533" y="688" width="390" height="58" rx="4" fill="{LIME_TINT}" stroke="{DARK}" stroke-width="1.2"/>')
    s.add(f'<rect x="545" y="698" width="54" height="17" rx="2.5" fill="{DARK}"/>')
    s.add(f'<text x="572" y="710" font-family="{FONT_MONO}" font-size="9.6" font-weight="700" fill="{LIME}" text-anchor="middle">REPAIR</text>')
    s.add(f'<text x="607" y="711" font-family="{FONT_MONO}" font-size="10.5" font-weight="700" fill="{DARK}">cards.repair_json / prev_id</text>')
    s.add(f'<text x="545" y="733" font-family="{FONT_SANS}" font-size="10.8" fill="{OLIVE}">原卡记录批次数与分段进度，修齐后一次换版</text>')

    # Stage 03 nodes (slightly narrower on right so approved return loop stays strictly inside panel x=1407)
    s.node(1002, 224, 344, 84, "校验协调 reconcile", ["汇总全卡段落结论 · 不以 stage 作条件", "复用未改段 / 开单 / 批量退回 / 交 04"], badge="IDEMPOTENT", code_id="checks.reconcile_card()")
    s.node(1002, 364, 344, 102, "按段联合 LLM 校验", ["整段+引用+全部证据一次核验", "错段不中断 · 超时记 card_id:block_id"], kind="key", badge="KEY", code_id="check_next_block()")
    s.edge([(1082, 308), (1082, 364)], DARK)
    s.pill(1046, 336, "unchecked", bg=CANVAS, border=DARK, size=9.6, mono=True)
    s.edge([(1278, 364), (1278, 308)], DARK, dashed=True)
    s.pill(1312, 336, "block verdict", fg=DARK, bg=LIME_TINT, border=DARK, size=9.0, mono=True)
    s.node(1002, 524, 344, 96, "按段人工复核 pending", ["初核后每存疑段开 1 单 · 原子裁决", "驳回不消他单 · 收齐裁决再汇总", "可直开归档 PDF，无需等索引发布"], kind="human", badge="HUMAN", code_id="GET/POST /reviews")
    s.edge([(1174, 466), (1174, 524)], ORANGE, dashed=True)
    s.pill(1174, 495, "初核收齐后按段开单", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.6)
    # approved / rejected return loop strictly inside Stage 03 panel (right edge 1407)
    s.edge([(1346, 572), (1380, 572), (1380, 286), (1346, 286)], DARK, dashed=True)
    s.pill(1372, 429, "裁决汇总", fg=DARK, bg=LIME_TINT, border=DARK, size=8.6)
    # terminal node
    s.node(1002, 658, 344, 82, "超限或无依据（接管/停止）", ["两轮耗尽或 null：自动判错交人工", "人工已驳回则停止不发布 · 无 V4"], kind="alert", badge="TERM", code_id="02 → 03 handoff")

    # Stage 04 nodes (cx=1656)
    s.node(1476, 224, 360, 86, "登记单卡任务", ["区分更新和失效，同一卡片串行", "核对当前版本及资格，巡检补漏"], badge="PER CARD", code_id="request_update()")
    s.node(1476, 354, 360, 96, "准备英文分块与向量", ["按陈述切块并绑 anchor_ids", "相同输入和模型配置复用向量", "过渡文字不单建向量，出处指向新版"], badge="REUSE", code_id="indexing_worker")
    s.edge([(1656, 310), (1656, 354)], DARK)
    s.pill(1656, 332, "仅更新合格卡", bg=CANVAS, border=DARK, size=9.8)
    s.node(1476, 494, 360, 100, "整卡发布", ["复查资格和向量本体", "一次提交全部映射，推进至 indexed", "失败只重试本卡，失效立即过滤"], kind="key_stable", badge="PUBLISHED", code_id="publish_card_index()")
    s.edge([(1656, 450), (1656, 494)], DARK)
    s.pill(1656, 472, "全部完成", bg=LIME_TINT, border=DARK, size=9.8)
    s.node(1476, 636, 360, 106, "跨语言检索与阅读", ["中英文检索英文证据 · 预算内作答", "证据不足明示 · session_id 单轮分组", "中文阅读按编号标记恢复引用并缓存"], kind="stable", badge="READ / QA", code_id="POST /api/v1/search")
    s.edge([(1656, 594), (1656, 636)], DARK)
    s.pill(1656, 615, "当前版可用", bg=LIME_TINT, border=DARK, size=9.6)

    # Cross-stage main handoff arrows (routed cleanly inside 34px gutters)
    # 01 -> 02
    s.edge([(444, 523), (496, 523), (496, 269), (548, 269)], DARK, width=2.2)
    s.pill(496, 396, "已归档当前版", bg=LIME, border=DARK, size=9.8)
    # 02 -> 03
    s.edge([(908, 424), (955, 424), (955, 262), (1002, 262)], DARK, width=2.2)
    s.pill(955, 343, "en · ok 交 03", bg=LIME, border=DARK, size=9.6)
    # 03 -> 04
    s.edge([(1346, 256), (1476, 256)], DARK, width=2.2)
    s.pill(1424, 240, "整卡通过", bg=LIME, border=DARK, size=9.6)
    # 02 notifies 04 only when an old card becomes invalid.
    s.edge([(728, 662), (728, 678), (522, 678), (522, 792), (1424, 792), (1424, 286), (1476, 286)], OLIVE, dashed=True, width=1.8)
    s.pill(1088, 792, "02 通知 04 停用旧卡映射 · 只传失效的 card_id，不启动翻译或向量计算", fg=DARK, bg=CARD_BG, border=OLIVE, size=10.2)

    # 3 cross-stage Bus panels (y=822..1038)
    by, bh, bw, bgap = 822, 214, 588, 29
    bx = [49, 49 + bw + bgap, 49 + 2 * (bw + bgap)]

    # BUS-A: Failures / retry
    s.panel(bx[0], by, bw, bh, "BUS-A", "异常重试总线 (failures)", "≤ 3 ATTEMPTS", ORANGE)
    steps_a = [("异常/超时", "不写业务结果"), ("写 failures", "module+ref_id"), ("自动退避重试", "30s / 2m"), ("转人工 retry", "回最早未完步")]
    for i, (t, sub) in enumerate(steps_a):
        nx = bx[0] + 18 + i * 141
        s.node(nx, by + 64, 124, 68, t, [sub], kind=("alert" if i in (0, 3) else "normal"), title_size=12.4, sub_size=10.0)
        if i < 3:
            s.edge([(nx + 124, by + 98), (nx + 141, by + 98)], ORANGE if i == 0 else DARK, width=1.6, r=2)
    s.add(f'<rect x="{bx[0]+18}" y="{by+150}" width="{bw-36}" height="48" rx="4" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1"/>')
    s.add(f'<text x="{bx[0]+30}" y="{by+171}" font-family="{FONT_SANS}" font-size="11.0" font-weight="700" fill="{DARK}">覆盖：intake / extractions / cards(含 repair·commit) / checks(card:block) / indexing</text>')
    s.add(f'<text x="{bx[0]+30}" y="{by+189}" font-family="{FONT_SANS}" font-size="10.8" fill="{OLIVE}">不包含：needs_review、人工复核工单 reviews、同步问答与阅读翻译失败</text>')
    # Vertical connector stub up to stage 01
    s.edge([(264, 822), (264, 768)], ORANGE, dashed=True, width=1.6)

    # BUS-B: Batch local repair & incremental verify loop (03 -> 02 -> 03)
    s.panel(bx[1], by, bw, bh, "BUS-B", "批量局部修复与增量复校 (03 → 02 → 03)", "≤ 2 ROUNDS", ORANGE)
    steps_b = [("收齐汇总退回", "传 check_ids 列表"), ("逐段独立修复", "只传本段与证据"), ("一次合并换版", "全卡锚点换新号"), ("新版增量校验", "未改通过段 reuse")]
    for i, (t, sub) in enumerate(steps_b):
        nx = bx[1] + 18 + i * 141
        s.node(nx, by + 64, 124, 68, t, [sub], kind=("alert" if i == 0 else ("key" if i == 2 else "normal")), title_size=12.4, sub_size=10.0)
        if i < 3:
            s.edge([(nx + 124, by + 98), (nx + 141, by + 98)], DARK, width=1.6, r=2)
    s.add(f'<rect x="{bx[1]+18}" y="{by+150}" width="{bw-36}" height="48" rx="4" fill="{LIME_TINT}" stroke="{DARK}" stroke-width="1.1"/>')
    s.add(f'<text x="{bx[1]+30}" y="{by+171}" font-family="{FONT_SANS}" font-size="11.2" font-weight="700" fill="{DARK}">原卡 cards.repair_json 跟踪批次数（≤2 轮）：超限或 null 按规则复核或停止</text>')
    s.add(f'<text x="{bx[1]+30}" y="{by+189}" font-family="{FONT_SANS}" font-size="10.8" fill="{OLIVE}">技术重试按段续跑不扣轮次  ·  驳回一段不消他单  ·  禁止自动生成 V4</text>')
    # Vertical stub tying to Stage 03 terminal / Stage 02
    s.edge([(1192, 768), (1192, 822)], ORANGE, dashed=True, width=1.6)

    # BUS-C: Version change & retraction (01 -> 04)
    s.panel(bx[2], by, bw, bh, "BUS-C", "换版与全族撤稿总线 (01 → 04)", "ATOMIC + GC", LIME)
    steps_c = [("换版 / 撤稿", "全族撤稿无回退"), ("同事务停用", "旧英文卡+工单"), ("实时过滤", "列表/检索/阅读"), ("延迟回收", "无引用才回收")]
    for i, (t, sub) in enumerate(steps_c):
        nx = bx[2] + 18 + i * 141
        s.node(nx, by + 64, 124, 68, t, [sub], kind=("alert" if i == 0 else ("key_stable" if i == 3 else "normal")), title_size=12.4, sub_size=10.0)
        if i < 3:
            s.edge([(nx + 124, by + 98), (nx + 141, by + 98)], DARK, width=1.6, r=2)
    s.add(f'<rect x="{bx[2]+18}" y="{by+150}" width="{bw-36}" height="48" rx="4" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1"/>')
    s.add(f'<text x="{bx[2]+30}" y="{by+171}" font-family="{FONT_SANS}" font-size="11.5" font-weight="700" fill="{DARK}">换版只停旧版；撤稿覆盖全族。共享向量不能随旧映射删除。</text>')
    s.add(f'<text x="{bx[2]+30}" y="{by+189}" font-family="{FONT_SANS}" font-size="11" fill="{OLIVE}">管理员撤稿：POST /api/v1/papers/{{paper_id}}/retract  ·  重复请求保留首次撤稿时间</text>')
    s.edge([(1656, 822), (1656, 768)], DARK, dashed=True, width=1.6)

    # Footer legend
    fy = 1072 + 34
    lx = 32
    for kind, lbl in [
        ("start", "起始态"),
        ("normal", "常规状态"),
        ("key", "关键状态"),
        ("gate", "门禁 / 人工节点"),
        ("stable", "稳态 / 终态双框"),
        ("solid", "主链交接"),
        ("dash", "异步 / 条件分支"),
        ("orange_dash", "异常 / 复核 / 回退"),
    ]:
        lx = s.legend_item_swatch(lx, fy, kind, lbl)
    s.add(
        f'<text x="{1920-28}" y="{fy+4.5}" font-family="{FONT_SANS}" font-size="12" fill="{CHASSIS}" text-anchor="end">'
        f'沙盘与静图不等于正式规则 · 以 KDL_需求接口 流程文档为准</text>'
    )
    return s.render()


def build_engineering_fsm() -> str:
    # Load authoritative service topology from tools/topology.py
    raw = topology.SOURCE.read_bytes().decode("utf-8")
    groups, topo_nodes, _ = topology.read_graph(raw)
    svc_ids = [k for k, v in groups.items() if v == "serviceGrid"]
    svc_edges = [(k, e[0], e[1], len(e) == 3) for k in svc_ids for e in topo_nodes[k]["links"]]

    # Exact layout for all 27 service nodes
    # Columns: 01 intake, 02 extraction/carding, 03 verification, 04 indexing/usage, bottom recovery bus
    nw, nh = 330, 82
    col_x = [118, 624, 1130, 1636]
    # Left outer canvas x=24 -> col_x[0]=118 (94px room for version_change rail!)
    # Gutters: 624-448=176, 1130-954=176, 1636-1460=176, right margin=2200-1966=234!

    pos: dict[str, tuple[float, float, float, float]] = {
        # Col 1 (01)
        "upload":    (col_x[0], 172, nw, nh),
        "evidence":  (col_x[0], 314, nw, nh),
        "gate":      (col_x[0], 456, nw, nh),
        "archive":   (col_x[0], 598, nw, nh),
        "decide":    (col_x[0], 748, nw, nh),
        "lifecycle": (col_x[0], 898, nw, nh),
        "retract":   (col_x[0], 1044, nw, nh),
        # Col 2 (02)
        "extract":   (col_x[1], 198, nw, nh),
        "generate":  (col_x[1], 354, nw, nh),
        "bind":      (col_x[1], 510, nw, nh),
        "rewrite":   (col_x[1], 832, nw, nh),
        "handoff":   (col_x[1], 990, nw, nh),
        # Col 3 (03)
        "reconcile": (col_x[2], 198, nw, nh),
        "check":     (col_x[2], 358, nw, nh),
        "queue":     (col_x[2], 518, nw, nh),
        "decision":  (col_x[2], 678, nw, nh),
        "eligible":  (col_x[2], 842, nw, nh),
        "sweep":     (col_x[2], 1002, nw, nh),
        # Col 4 (04)
        "request":   (col_x[3], 198, nw, nh),
        "build":     (col_x[3], 358, nw, nh),
        "activate":  (col_x[3], 518, nw, nh),
        "search":    (col_x[3], 678, nw, nh),
        "read":      (col_x[3], 842, nw, nh),
        "translate": (col_x[3], 948, nw, nh),
        "list":      (col_x[3], 1054, nw, nh),
        # Recovery row
        "failure":   (586, 1344, 380, 86),
        "retry":     (1196, 1344, 380, 86),
    }

    if set(pos.keys()) != set(svc_ids):
        missing = set(svc_ids) - set(pos.keys())
        extra = set(pos.keys()) - set(svc_ids)
        raise ValueError(f"Engineering FSM node mismatch! missing={missing}, extra={extra}")

    meta: dict[str, tuple[str, str, str, str]] = {
        # id: (Chinese title, entry/route, badge, kind_override)
        "upload":    ("上传 PDF", "`POST /api/v1/intakes`", "HTTP", "normal"),
        "evidence":  ("读取 PDF 证据", "`pdf_service.read_evidence()`", "ASYNC", "normal"),
        "gate":      ("元数据门禁", "`metadata_service.build_and_gate()`", "GATE", "gate"),
        "archive":   ("判重与归档", "`paper_service.persist_and_archive()`", "KEY", "key"),
        "decide":    ("人工改判", "`POST /api/v1/intakes/{id}/decision`", "HTTP", "human"),
        "lifecycle": ("换版与撤稿协调", "`apply_paper_lifecycle_change()`", "KEY", "key"),
        "retract":   ("管理员撤稿（所有版本）", "`POST /api/v1/papers/{paper_id}/retract`", "HTTP", "alert"),
        "extract":   ("提取全文", "`MinerU · extract_paper()`", "ASYNC", "normal"),
        "generate":  ("生成英文主卡", "`DeepSeek · ensure_en_card()`", "KEY", "key"),
        "bind":      ("定位引用锚点", "`anchors.py · persist_card()`", "ASYNC", "normal"),
        "translate": ("按需翻译与缓存", "`get_reading_card() · lang=zh`", "HTTP", "dashed"),
        "rewrite":   ("批量局部修复", "`cards.repair_card(card_id,check_ids)`", "ASYNC", "alert"),
        "handoff":   ("超限接管或停止", "`2 rounds / null → 复核或停止`", "TERM", "alert"),
        "reconcile": ("协调与汇总", "`checks.reconcile_card(card_id)`", "IDEMPOTENT", "normal"),
        "check":     ("按段联合校验", "`DeepSeek · check_next_block()`", "KEY", "key"),
        "queue":     ("按段复核队列", "`GET /api/v1/reviews`", "HTTP", "human"),
        "decision":  ("按段提交裁决", "`POST /api/v1/reviews/{id}/decision`", "HTTP", "human"),
        "eligible":  ("索引资格校验", "`indexing.is_indexable(card_id)`", "ASYNC", "normal"),
        "sweep":     ("定时补扫", "`workers/scheduler.py`", "ASYNC", "dashed"),
        "request":   ("登记更新或失效", "`indexing.request_update()`", "PER CARD", "normal"),
        "build":     ("陈述分块与向量复用", "`chunk_card() + anchor_ids`", "ASYNC", "normal"),
        "activate":  ("按卡完整发布", "`publish_card_index()`", "KEY", "key_stable"),
        "search":    ("检索与问答", "`POST /api/v1/search`", "HTTP", "normal"),
        "read":      ("阅读卡片与原件", "`/papers/{id}/card · /files/{id}/content`", "HTTP", "normal"),
        "list":      ("条件筛选列表", "`search/paper_search.py`", "HTTP", "normal"),
        "failure":   ("失败队列", "`GET /api/v1/failures`", "HTTP", "alert"),
        "retry":     ("重试任务", "`POST /api/v1/failures/{id}/retry`", "HTTP", "normal"),
    }

    s = SVG(
        2200,
        1540,
        f"CLB 全链路业务拓扑 · 工程对照版（{len(svc_ids)} 节点 / {len(svc_edges)} 条连线）",
        "与 tools/topology.py 严格对齐的完整 27 个服务节点与 42 条服务连线静态工程对照图。",
    )
    s.frame(
        f"CLB 全链路业务拓扑 · 工程对照版（{len(svc_ids)} 节点 / {len(svc_edges)} 连线）",
        "完整呈现服务节点逻辑入口、HTTP / 后台 / 人工边界与全部主链/条件连线  ·  自动校验对齐 tools/topology.py",
        "CLB // FSM-02 ENGINEERING",
        "工程对照版",
    )

    # 4 faint stage column background panels (y=120..1156)
    stage_hdrs = [
        ("01", "收件与入库", "INTAKE"),
        ("02", "提炼与成卡", "EXTRACTION & CARDING"),
        ("03", "校验与复核", "VERIFICATION & REVIEW"),
        ("04", "索引与使用", "INDEXING & USAGE"),
    ]
    for i, (num, stitle, stag) in enumerate(stage_hdrs):
        px = col_x[i] - 18
        pw = nw + 36
        s.add(f'<rect x="{px}" y="118" width="{pw}" height="1028" rx="6" fill="{CARD_BG}" fill-opacity="0.72" stroke="{OLIVE}" stroke-width="1.2"/>')
        s.add(f'<path d="M{px} 124Q{px} 118 {px+6} 118H{px+pw-6}Q{px+pw} 118 {px+pw} 124V154H{px}Z" fill="{DARK}"/>')
        s.add(f'<rect x="{px+10}" y="125" width="30" height="21" rx="3" fill="{LIME}"/>')
        s.add(f'<text x="{px+25}" y="140" font-family="{FONT_MONO}" font-size="11.5" font-weight="700" fill="{DARK}" text-anchor="middle">{num}</text>')
        s.add(f'<text x="{px+48}" y="141" font-family="{FONT_SANS}" font-size="14" font-weight="700" fill="{WHITE}">{esc(stitle)}</text>')
        s.add(f'<text x="{px+pw-12}" y="140" font-family="{FONT_MONO}" font-size="9.5" fill="{CHASSIS}" text-anchor="end">{esc(stag)}</text>')

    # Dedicated recovery panel at bottom
    s.add(f'<rect x="42" y="1224" width="2116" height="232" rx="6" fill="{CARD_BG}" fill-opacity="0.88" stroke="{DARK}" stroke-width="1.6"/>')
    s.add(f'<path d="M42 1230Q42 1224 48 1224H2152Q2158 1224 2158 1230V1260H42Z" fill="{DARK}"/>')
    s.add(f'<rect x="54" y="1231" width="44" height="21" rx="3" fill="{ORANGE}"/>')
    s.add(f'<text x="76" y="1246" font-family="{FONT_MONO}" font-size="11" font-weight="700" fill="{WHITE}" text-anchor="middle">REC</text>')
    s.add(f'<text x="108" y="1247" font-family="{FONT_SANS}" font-size="14" font-weight="700" fill="{WHITE}">统一异常与重试总线（failures / retry）</text>')
    s.add(f'<text x="2142" y="1246" font-family="{FONT_MONO}" font-size="10.5" fill="{CHASSIS}" text-anchor="end">5 条写入 failures 总线 + 5 条 retry 回跳总线 + 1 条 ref_id 联动</text>')

    # Bus guide rails inside recovery panel
    s.add(f'<line x1="68" y1="1288" x2="2132" y2="1288" stroke="{ORANGE}" stroke-width="2" stroke-dasharray="6 4" opacity="0.5"/>')
    s.add(f'<text x="70" y="1281" font-family="{FONT_MONO}" font-size="9.5" font-weight="700" fill="{ORANGE}">INBOUND FAILURE BUS (module + ref_id)</text>')
    s.add(f'<line x1="68" y1="1316" x2="2132" y2="1316" stroke="{OLIVE}" stroke-width="2" stroke-dasharray="6 4" opacity="0.5"/>')
    s.add(f'<text x="2130" y="1309" font-family="{FONT_MONO}" font-size="9.5" font-weight="700" fill="{OLIVE}" text-anchor="end">OUTBOUND RETRY BUS (earliest unfinished step)</text>')

    # Draw all 27 nodes
    for nid, (x, y, w, h) in pos.items():
        title, entry, badge, kind = meta[nid]
        if topo_nodes[nid]["key"] and kind not in ("key", "key_stable"):
            kind = "key"
        s.node(x, y, w, h, title, [entry], kind=kind, badge=badge, code_id=nid, title_size=14, sub_size=10.4)

    # Track rendered edges to assert exact 1:1 match with tools/topology.py
    rendered: set[tuple[str, str]] = set()

    def e(src: str, dst: str, pts: list[tuple[float, float]], label: str = "", lpos: tuple[float, float] | None = None, color: str | None = None, dashed: bool | None = None, width: float = 1.65, size: float = 9.0, opacity: float = 1.0, pill_bg: str = CARD_BG) -> None:
        match = [ed for ed in svc_edges if ed[0] == src and ed[1] == dst]
        if not match:
            raise ValueError(f"Edge not in topology.py: {src} -> {dst}")
        _, _, raw_lbl, is_cond = match[0]
        if (src, dst) in rendered:
            raise ValueError(f"Duplicate rendered edge: {src} -> {dst}")
        rendered.add((src, dst))
        dsh = is_cond if dashed is None else dashed
        col = color or (OLIVE if dsh else DARK)
        s.edge(pts, color=col, dashed=dsh, width=width, opacity=opacity, r=7)
        if label and lpos:
            fg = ORANGE if col == ORANGE else (OLIVE if col == OLIVE else DARK)
            s.pill(lpos[0], lpos[1], label, fg=fg, bg=pill_bg, border=col, size=size, mono=True)

    # Helper anchors
    def L(n: str, dy: float = 41) -> tuple[float, float]: return (pos[n][0], pos[n][1] + dy)
    def R(n: str, dy: float = 41) -> tuple[float, float]: return (pos[n][0] + pos[n][2], pos[n][1] + dy)
    def T(n: str, dx: float = 165) -> tuple[float, float]: return (pos[n][0] + dx, pos[n][1])
    def B(n: str, dx: float = 165) -> tuple[float, float]: return (pos[n][0] + dx, pos[n][1] + pos[n][3])

    c1x, c2x, c3x, c4x = col_x[0] + 165, col_x[1] + 165, col_x[2] + 165, col_x[3] + 165

    # ---- 1. Col 1 internal (7 edges) ----
    e("upload", "evidence", [B("upload"), T("evidence")], "202", (c1x, 284))
    e("evidence", "gate", [B("evidence"), T("gate")], "metadata_json", (c1x, 426))
    e("gate", "archive", [B("gate"), T("archive")], "ok", (c1x, 568))
    e("archive", "decide", [B("archive", 110), T("decide", 110)], "needs_review", (col_x[0] + 96, 714), color=ORANGE)
    e("decide", "archive", [T("decide", 220), B("archive", 220)], "decision", (col_x[0] + 236, 714), color=DARK)
    e("archive", "lifecycle", [L("archive", 56), (70, 654), (70, 939), L("lifecycle", 41)], "version_chg", (70, 804), color=ORANGE, width=1.55)
    e("retract", "lifecycle", [T("retract"), B("lifecycle")], "retraction", (c1x, 1012), color=ORANGE)

    # ---- 2. Col 1 -> Col 2 / Col 4 (2 edges) ----
    e("archive", "extract", [R("archive", 32), (506, 630), (506, 239), L("extract", 41)], "enqueue_full_extraction", (536, 214), width=2.0, pill_bg=LIME_TINT)
    e("lifecycle", "request", [R("lifecycle", 41), (484, 939), (484, 1196), (1606, 1196), (1606, 264), L("request", 66)], "request_update(reason, paper_id)", (1048, 1196), color=ORANGE, width=1.7)

    # ---- 3. Col 2 internal (4 edges) ----
    e("extract", "generate", [B("extract"), T("generate")], "text_file_id", (c2x, 317))
    e("generate", "bind", [B("generate"), T("bind")], "evidence", (c2x, 473))
    e("rewrite", "bind", [L("rewrite", 28), (596, 860), (596, 560), L("bind", 50)], "persist_card", (596, 704), color=DARK, width=1.55, size=8.4)
    e("rewrite", "handoff", [B("rewrite"), T("handoff")], "2 rounds / null", (c2x, 952), color=ORANGE)

    # ---- 4. Col 2 -> Col 3 / Col 4 (2 edges) ----
    e("bind", "reconcile", [R("bind", 34), (1002, 544), (1002, 239), L("reconcile", 41)], "reconcile_card", (1042, 294), width=2.0, pill_bg=LIME_TINT)
    e("bind", "request", [R("bind", 60), (982, 570), (982, 1168), (1584, 1168), (1584, 248), L("request", 50)], "card_invalidated · old card_id", (1256, 1168), color=OLIVE, width=1.65)

    # ---- 5. Col 3 internal (7 edges) ----
    e("reconcile", "check", [B("reconcile", 110), T("check", 110)], "unchecked", (col_x[2] + 110, 319))
    e("check", "reconcile", [T("check", 226), B("reconcile", 226)], "block verdict", (col_x[2] + 226, 319), color=DARK, pill_bg=LIME_TINT)
    e("reconcile", "queue", [L("reconcile", 72), (1064, 270), (1064, 559), L("queue", 41)], "uncertain", (1064, 502), color=ORANGE, size=8.4)
    e("queue", "decision", [B("queue"), T("decision")], "pending", (c3x, 639), color=ORANGE)
    e("decision", "reconcile", [R("decision", 22), (1492, 700), (1492, 224), R("reconcile", 26)], "approved / rejected", (1492, 476), color=DARK, pill_bg=LIME_TINT)
    e("reconcile", "eligible", [R("reconcile", 54), (1516, 252), (1516, 868), R("eligible", 26)], "all pass", (1516, 616), width=1.9, pill_bg=LIME_TINT)
    e("sweep", "reconcile", [R("sweep", 41), (1544, 1043), (1544, 210), R("reconcile", 12)], "reconcile_card", (1544, 796), color=OLIVE)

    # ---- 6. Col 3 -> Col 2 batch repair edge (1 edge) ----
    e("reconcile", "rewrite", [L("reconcile", 54), (1030, 252), (1030, 868), R("rewrite", 36)], "fail · check_ids", (1030, 742), color=ORANGE, width=1.8, size=8.6)

    # ---- 7. Col 3 -> Col 4 (1 edge) ----
    e("eligible", "request", [R("eligible", 54), (1564, 896), (1564, 232), L("request", 34)], "is_indexable · card_update", (1558, 342), width=2.0, pill_bg=LIME_TINT)

    # ---- 8. Col 4 internal (6 edges) ----
    e("request", "build", [B("request"), T("build")], "request_update", (c4x, 319))
    e("build", "activate", [B("build"), T("activate")], "ready", (c4x, 479))
    e("activate", "search", [B("activate"), T("search")], "published", (c4x, 639), width=2.0, pill_bg=LIME_TINT)
    e("search", "read", [B("search"), T("read")], "citations.refs", (c4x, 801))
    e("read", "translate", [B("read"), T("translate")], "lang=zh", (c4x, 936), color=OLIVE)
    e("search", "list", [R("search", 56), (2028, 734), (2028, 1095), R("list", 41)], "filters", (2028, 922), color=OLIVE)

    # ---- 9. Col 4 -> Col 3 (1 edge) ----
    e("search", "eligible", [L("search", 26), (1596, 704), (1596, 874), R("eligible", 32)], "is_indexable", (1586, 756), color=OLIVE, width=1.55)

    # ---- 10. Recovery panel edges (11 edges: failure->retry + 5 ->failure + 5 retry->) ----
    e("failure", "retry", [R("failure", 43), L("retry", 43)], "ref_id", (1081, 1387), color=ORANGE, width=1.9)

    # 5 outbound -> failure (orange dashed, routed cleanly along outer left/gutter lanes down to y=1288 trunk!)
    fail_routes = [
        ("gate",     [R("gate", 62), (468, 518), (468, 1288), (680, 1288), T("failure", 94)],     "intake",      (468, 1102)),
        ("extract",  [L("extract", 60), (528, 258), (528, 1288), (726, 1288), T("failure", 140)], "extractions", (528, 1068)),
        ("generate", [L("generate", 60), (548, 414), (548, 1288), (776, 1288), T("failure", 190)], "cards",      (548, 1034)),
        ("check",    [L("check", 24), (1094, 382), (1094, 1288), (826, 1288), T("failure", 240)], "checks",      (1094, 1102)),
        ("build",    [R("build", 28), (2082, 386), (2082, 1288), (876, 1288), T("failure", 290)], "indexing",    (2082, 1102)),
    ]
    for src, pts, lbl, lpos in fail_routes:
        e(src, "failure", pts, lbl, lpos, color=ORANGE, width=1.35, size=8.6, opacity=0.84, pill_bg=ORANGE_TINT)

    # 5 inbound retry -> target (olive dashed, routed along y=1316 trunk cleanly back up!)
    retry_routes = [
        ("gate",     [T("retry", 90),  (1286, 1316), (456, 1316), (456, 488), R("gate", 32)],     "retry", (456, 1142)),
        ("extract",  [T("retry", 140), (1336, 1316), (514, 1316), (514, 222), L("extract", 24)],  "retry", (514, 1142)),
        ("generate", [T("retry", 190), (1386, 1316), (576, 1316), (576, 376), L("generate", 22)], "retry", (576, 1142)),
        ("check",    [T("retry", 240), (1436, 1316), (1110, 1316), (1110, 428), L("check", 70)],  "retry", (1110, 1142)),
        ("build",    [T("retry", 290), (1486, 1316), (2126, 1316), (2126, 412), R("build", 54)],  "retry", (2126, 1142)),
    ]
    for dst, pts, lbl, lpos in retry_routes:
        e("retry", dst, pts, lbl, lpos, color=OLIVE, width=1.25, size=8.4, opacity=0.78, pill_bg=CARD_BG)

    # Strict programmatic assertion against tools/topology.py
    expected = {(a, b) for a, b, _, _ in svc_edges}
    if rendered != expected:
        raise ValueError(f"Engineering edge mismatch! missing={expected - rendered}, extra={rendered - expected}")

    # Footer legend
    fy = 1472 + 34
    lx = 32
    for kind, lbl in [
        ("normal", "常规节点"),
        ("key", "关键节点 (key=true)"),
        ("gate", "门禁 / 人工 / 异常"),
        ("stable", "稳态双框"),
        ("solid", "主流程实线"),
        ("dash", "异步 / 重试 / 条件虚线"),
        ("orange_dash", "异常 / 修复 / 换版撤稿"),
    ]:
        lx = s.legend_item_swatch(lx, fy, kind, lbl)
    s.add(
        f'<text x="{2200-28}" y="{fy+4.5}" font-family="{FONT_MONO}" font-size="11.5" font-weight="700" fill="{LIME}" text-anchor="end">'
        f'VERIFIED AGAINST tools/topology.py · {len(svc_ids)} SERVICE NODES · {len(svc_edges)} SERVICE LINKS</text>'
    )
    return s.render(), len(svc_ids), len(svc_edges)


def build_state_machines() -> str:
    s = SVG(
        1920,
        1260,
        "CLB 核心对象状态机汇总（FSM）",
        "展示 intake、papers、cards、anchors+reviews 与 英文索引 五大核心对象的状态迁移、守卫条件与终态边界。",
    )
    s.frame(
        "CLB 核心对象状态机汇总（FSM）",
        "覆盖 intake · papers · cards · anchors + reviews · 英文索引 五大核心实体迁移、并发守卫与终态约束",
        "CLB // FSM-03 STATE MACHINES",
        "核心对象 FSM",
    )

    # Panel 01: intake (top-left)
    s.panel(44, 122, 900, 372, "01", "intake · 收件记录（查询推导态 state）", "不落库 · DERIVED", ORANGE)
    s.start_beacon(92, 232, "")
    s.edge([(103, 232), (144, 232)], DARK)
    s.node(144, 192, 260, 80, "processing", ["202 已受理 · 等待或处理中", "或门禁过/改判后待重跑"], badge="ACTIVE", code_id="state")
    s.edge([(404, 232), (558, 232)], DARK, width=2.2)
    s.pill(481, 214, "decision + paper_id", bg=LIME_TINT, border=DARK, size=9.2, mono=True)
    s.node(558, 190, 338, 84, "completed（稳态）", ["duplicate / create_version / create_paper", "且 paper_id 非空 · 已交接归档"], kind="stable", badge="DONE", code_id="state")

    s.node(144, 326, 330, 80, "needs_review", ["弱线索命中 · 不进入 failures", "按人工结论归档，不再自动判重"], kind="human", badge="HUMAN", code_id="decision='needs_review'")
    s.node(558, 326, 338, 80, "failed", ["门禁未过/读取或补全失败 · decision=NULL", "自动重试 2 次 · 共尝试 3 次"], kind="alert", badge="RETRY", code_id="failures(intake)")
    # Transitions (route processing->failed cleanly through the open channel below processing, never across completed!)
    s.edge([(224, 272), (224, 326)], ORANGE, dashed=True)
    s.pill(184, 299, "弱线索", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.5)
    s.edge([(344, 326), (344, 272)], DARK, dashed=True)
    s.pill(386, 299, "人工改判", fg=DARK, bg=CARD_BG, border=DARK, size=9.5)
    s.edge([(404, 256), (454, 256), (454, 299), (656, 299), (656, 326)], ORANGE, dashed=True)
    s.pill(554, 299, "门禁失败/异常", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.5)
    s.edge([(784, 326), (784, 274)], DARK, dashed=True)
    s.pill(830, 299, "重试恢复", fg=DARK, bg=CARD_BG, border=DARK, size=9.5)
    # Enum strip
    s.add(f'<rect x="64" y="424" width="860" height="52" rx="4" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1"/>')
    s.add(f'<text x="78" y="446" font-family="{FONT_MONO}" font-size="10.8" font-weight="700" fill="{DARK}">metadata_status: ok | incomplete | conflict | failed</text>')
    s.add(f'<text x="78" y="465" font-family="{FONT_MONO}" font-size="10.8" fill="{OLIVE}">doi_status: pending | found | not_found | failed   ·   无 DOI 不阻塞判重</text>')

    # Panel 02: papers (top-right)
    s.panel(976, 122, 900, 372, "02", "papers · 文献里程碑（stage）与撤稿（retracted_at）", "只进不退 · MONOTONIC", LIME)
    s.add(f'<rect x="996" y="180" width="860" height="28" rx="4" fill="{LIME_TINT}" stroke="{DARK}" stroke-width="1"/>')
    s.add(f'<text x="1426" y="198.5" font-family="{FONT_SANS}" font-size="11.5" font-weight="700" fill="{DARK}" text-anchor="middle">papers.stage 是历史最高里程碑（只前进不回退 · 不用于补扫 · 不代替当前索引资格）</text>')
    stages = [("identified", "01 建档"), ("archived", "01 归档"), ("extracted", "02 提取"), ("carded", "02 英文卡"), ("checked", "03 全段通过"), ("indexed", "04 入索引")]
    s.start_beacon(1008, 270, "")
    s.edge([(1019, 270), (1040, 270)], DARK, width=1.8, r=2)
    for i, (st, sub) in enumerate(stages):
        nx = 1040 + i * 138
        kind = "key_stable" if i == 5 else ("key" if i == 4 else "normal")
        s.node(nx, 234, 118, 72, st, [sub], kind=kind, title_size=12.4, sub_size=10.2)
        if i < 5:
            s.edge([(nx + 118, 270), (nx + 138, 270)], DARK, width=1.8, r=2)
    # Retraction sub-band
    s.add(f'<rect x="996" y="330" width="860" height="146" rx="5" fill="{ORANGE_TINT}" stroke="{ORANGE}" stroke-width="1.5" stroke-dasharray="6 4"/>')
    s.add(f'<text x="1012" y="354" font-family="{FONT_MONO}" font-size="11.5" font-weight="700" fill="{ORANGE}">管理员撤稿：POST /api/v1/papers/{{paper_id}}/retract  ·  所有版本写入 retracted_at，历史进度不变</text>')
    s.node(1018, 372, 240, 74, "正常有效", ["`retracted_at IS NULL`", "当前版可提取/核验/检索"], kind="normal", title_size=13.5, sub_size=10.2)
    s.edge([(1258, 409), (1446, 409)], ORANGE, width=2.2)
    s.pill(1352, 391, "人工撤稿（全族生效）", fg=ORANGE, bg=WHITE, border=ORANGE, size=9.8)
    s.node(1446, 372, 386, 74, "已撤稿（终态不回退）", ["retracted_at != NULL · 保留行与历史 stage", "同事务停英文卡+消单 · 查询立即过滤 · 通知 04"], kind="alert", badge="TERM", title_size=13.2, sub_size=10.0)

    # Panel 03: cards (mid-left)
    s.panel(44, 518, 900, 362, "03", "cards · 英文卡片版本（status）", "MAX 1 OK / PAPER", LIME)
    s.start_beacon(92, 628, "")
    s.edge([(103, 628), (144, 628)], DARK)
    s.node(144, 588, 232, 80, "generating", ["英文 LLM 生成 / 局部修复", "保存前检查结构和引用"], badge="RUNNING", code_id="status")
    s.edge([(376, 628), (528, 628)], DARK, width=2.2)
    s.pill(452, 610, "结构与定位通过", bg=LIME_TINT, border=DARK, size=9.8)
    s.node(528, 584, 368, 88, "ok（成卡成功）", ["部分唯一：每篇文献 至多 1 张", "previous_card_id 链向旧版 · 停旧 ok"], kind="key", badge="KEY", code_id="status='ok'")

    s.node(144, 718, 300, 82, "failed", ["无正文 / 任一非空段缺有效锚点", "写 failures(cards) · 不交 03"], kind="alert", badge="FAIL", code_id="status='failed'")
    s.node(528, 718, 368, 82, "superseded（已替代）", ["换版 / 全族撤稿 / 批量修复替旧版", "立即停用旧映射与旧版译文缓存"], kind="dashed", badge="RETIRED", code_id="status='superseded'")
    s.edge([(260, 668), (260, 718)], ORANGE, dashed=True)
    s.pill(200, 693, "校验/定位失败", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.4)
    s.edge([(712, 672), (712, 718)], ORANGE, dashed=True)
    s.pill(782, 695, "换版/撤稿/修复替代", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.4)

    s.add(f'<rect x="64" y="816" width="860" height="48" rx="4" fill="{LIME_TINT}" stroke="{DARK}" stroke-width="1.2"/>')
    s.add(f'<text x="78" y="838" font-family="{FONT_SANS}" font-size="11.3" font-weight="700" fill="{DARK}">原卡 cards.repair_json 跟踪批量修复（root_card_id / repair_no ≤2 / check_ids / 分段进度）</text>')
    s.add(f'<text x="78" y="855" font-family="{FONT_SANS}" font-size="10.6" fill="{OLIVE}">V1 → V2 → V3 仍失败或 null：自动判错交人工复核，人工已驳回则停止不发布，无自动 V4</text>')

    # Panel 04: anchors + checks + reviews (mid-right)
    s.panel(976, 518, 900, 362, "04", "anchors · checks · reviews 按段联合联动", "PER-BLOCK TX", ORANGE)
    # Upper band: anchors.state
    s.add(f'<text x="998" y="576" font-family="{FONT_MONO}" font-size="10.8" font-weight="700" fill="{DARK}">anchors.state（整段同步随 current_check_id 更新 · round_no 整段递增防迟到）</text>')
    s.start_beacon(1008, 633, "")
    s.edge([(1019, 633), (1040, 633)], DARK)
    s.node(1040, 600, 198, 66, "extracted", ["`round_no = 1`", "待按段校验"], title_size=13.0, sub_size=9.8)
    s.node(1312, 600, 160, 66, "verified", ["pass / 人工 / reuse"], kind="stable", badge="PASS", title_size=12.6, sub_size=9.6)
    s.node(1498, 600, 164, 66, "uncertain", ["初核后按段开单"], kind="human", badge="WAIT", title_size=12.6, sub_size=9.6)
    s.node(1688, 600, 164, 66, "disputed", ["汇总批量退 02"], kind="alert", badge="FAIL", title_size=12.6, sub_size=9.6)
    s.edge([(1238, 633), (1312, 633)], DARK)
    s.pill(1275, 615, "pass/reuse", bg=LIME_TINT, border=DARK, size=8.8, mono=True)
    s.edge([(1140, 600), (1140, 588), (1580, 588), (1580, 600)], ORANGE, dashed=True, width=1.4, r=4)
    s.edge([(1140, 666), (1140, 678), (1770, 678), (1770, 666)], ORANGE, dashed=True, width=1.4, r=4)

    # Lower band: reviews.status
    s.add(f'<text x="998" y="707" font-family="{FONT_MONO}" font-size="10.8" font-weight="700" fill="{ORANGE}">reviews.status（同卡同段至多 1 张 pending · 驳回不消他单 · 阻止索引）</text>')
    s.node(1018, 718, 224, 78, "pending", ["初核收齐后按存疑段开单", "原子提交决策 (409 防重)"], kind="human", badge="PENDING", title_size=12.8, sub_size=9.5)
    s.node(1312, 718, 164, 78, "approved", ["补人工 pass → 整段 verified", "调 reconcile_card()"], kind="normal", title_size=12.6, sub_size=9.1)
    s.node(1498, 718, 168, 78, "rejected", ["补人工 fail → 整段 disputed", "不消他单 · 收齐批量退回"], kind="alert", title_size=12.6, sub_size=9.1)
    s.node(1688, 718, 164, 78, "cancelled", ["幂等 cancel_pending", "换卡 / 停止 / 换版 / 撤稿"], kind="dashed", title_size=12.6, sub_size=9.2)
    s.edge([(1242, 757), (1312, 757)], DARK)
    s.edge([(1580, 666), (1580, 690), (1130, 690), (1130, 718)], ORANGE, dashed=True, width=1.45, r=5)
    s.edge([(1130, 796), (1130, 807), (1582, 807), (1582, 796)], ORANGE, dashed=True, width=1.3, r=4)
    s.edge([(1210, 796), (1210, 817), (1770, 817), (1770, 796)], OLIVE, dashed=True, width=1.3, r=4)

    s.add(f'<rect x="996" y="828" width="860" height="36" rx="4" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1"/>')
    s.add(f'<text x="1010" y="850" font-family="{FONT_SANS}" font-size="10.9" font-weight="700" fill="{DARK}">交接条件：所有非空段有证据且本版通过（含 reuse）、无 pending → checked → 04   |   超时记 card_id:block_id</text>')

    # Derived per-card availability, not a separate lifecycle table.
    s.panel(44, 904, 1832, 248, "05", "英文索引 · 单卡可用性（按资格与完整性判断）", "PER CARD · SHARED VECTORS", LIME)
    s.node(68, 982, 290, 128, "收到发布通知", ["03 · card_update", "全部非空段有锚点且通过", "无未结工单", "复查当前版本与撤稿状态"], kind="dashed", badge="CHECK", title_size=13.5, sub_size=10.3)
    s.edge([(358, 1046), (464, 1046)], DARK, width=1.9)
    s.node(464, 994, 278, 104, "准备英文向量", ["同卡互斥 · 陈述切分绑 anchor_ids", "复用相同输入与配置的向量", "准备中的内容不可检索"], badge="REUSE", title_size=14, sub_size=10.1)
    s.edge([(742, 1046), (864, 1046)], DARK, width=2.3)
    s.pill(803, 1026, "完整且有效", bg=LIME_TINT, border=DARK, size=9.8)
    s.node(864, 992, 314, 108, "整卡已发布", ["事务内提交全部映射", "首次发布推进至 indexed", "中英文查询均命中英文段落"], kind="key_stable", badge="PUBLISHED", title_size=13.8, sub_size=10.2)
    s.edge([(1178, 1022), (1296, 1022)], DARK, width=2.0)
    s.pill(1237, 1004, "换版或撤稿", bg=CANVAS, border=DARK, size=9.6)
    s.node(1296, 976, 250, 76, "立即隐藏", ["旧版与译文均不再展示", "历史问答快照保留"], kind="dashed", badge="RETIRED", title_size=13.2, sub_size=10.0)
    s.edge([(603, 994), (603, 964), (1421, 964), (1421, 976)], OLIVE, dashed=True, width=1.6, r=5)
    s.pill(1012, 964, "准备期间失效 → 丢弃迟到结果，不恢复旧版", fg=DARK, bg=CARD_BG, border=OLIVE, size=9.6)
    s.edge([(603, 1098), (603, 1122), (1296, 1122)], ORANGE, dashed=True, width=1.7, r=5)
    s.pill(946, 1122, "失败或超时 → failures · 只重试当前操作", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.6)
    s.node(1296, 1062, 250, 78, "等待重试", ["保留已准备好的向量", "三次尝试后转人工"], kind="alert", badge="FAIL", title_size=13.2, sub_size=9.8)
    s.edge([(1546, 1014), (1592, 1014)], DARK, dashed=True, width=1.7)
    s.node(1592, 994, 260, 108, "延迟回收", ["到期清理旧映射与缓存", "确认无保留映射和在途引用", "先清元数据，再清向量本体"], kind="stable", badge="GC", title_size=13.5, sub_size=10.0)

    # Footer legend
    fy = 1192 + 34
    lx = 32
    for kind, lbl in [
        ("start", "起始态"),
        ("normal", "常规状态"),
        ("key", "关键状态"),
        ("gate", "门禁 / 人工 / 异常"),
        ("stable", "稳态 / 终态双框"),
        ("solid", "正向迁移"),
        ("dash", "异步 / 失效 / 清理"),
        ("orange_dash", "失败 / 驳回 / 撤稿"),
    ]:
        lx = s.legend_item_swatch(lx, fy, kind, lbl)
    s.add(
        f'<text x="{1920-28}" y="{fy+4.5}" font-family="{FONT_SANS}" font-size="12" fill="{CHASSIS}" text-anchor="end">'
        f'对齐 docs/data-design.md（15 张表）与 01–04 结构梳理 · 沙盘演示不等于正式规则</text>'
    )
    return s.render()


def build_data_lineage() -> tuple[str, int, int]:
    """Generate the Workflow x Data Storage CRUD Dependency Matrix + 15-Table ER Lineage Strip."""
    raw = topology.SOURCE.read_bytes().decode("utf-8")
    groups, topo_nodes, _ = topology.read_graph(raw)
    data_ids = [k for k, v in groups.items() if v == "dataGrid"]
    data_link_count = sum(len(topo_nodes[k]["links"]) for k in data_ids)

    W, H = 2080, 1520
    s = SVG(
        W,
        H,
        "CLB 工作流 × 数据存储 CRUD 依赖矩阵与 15 表外键血缘",
        "零交叉呈现 01–04 工作流对 SQLite 主库、sqlite-vec 向量库、文件存储与阅读缓存的读写与写权边界、A5/A6 跨库约束及 15 表外键血缘。",
    )
    s.frame(
        "CLB 工作流 × 数据存储 CRUD 依赖矩阵与外键血缘",
        "写入职责与权威边界 · 跨库写入边界（A5）· 共享向量守卫（A6）· 15 张表静态外键血缘（65ff883 基线）",
        "CLB // FSM-04 DATA LINEAGE",
        "数据依赖与写权视图",
    )

    # =========================================================================
    # UPPER PANEL: Workflow x Data Storage CRUD Matrix (x=42..2038, y=118..1058)
    # =========================================================================
    px, py, pw, ph = 42, 118, 1996, 940
    s.panel(px, py, pw, ph, "MTX", "工作流 × 数据存储 CRUD 依赖矩阵（零交叉）", "15 TABLES + 2 STORES · WRITE SCOPE", LIME)

    label_x = 54
    label_w = 400
    grid_x = label_x + label_w  # 454
    col_w = 131  # 12 * 131 = 1572 -> ends at 2026

    # Stage group header band (y=168..196)
    stage_groups = [
        (0, 3, "01", "收件与入库", DARK),
        (3, 3, "02", "提炼与成卡（仅英文）", DARK),
        (6, 2, "03", "校验与复核", DARK),
        (8, 4, "04", "按卡增量索引 · 跨语言问答与按需阅读", DARK),
    ]
    s.add(f'<rect x="{label_x}" y="168" width="{label_w-6}" height="94" rx="4" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1"/>')
    s.add(f'<text x="{label_x+14}" y="198" font-family="{FONT_SANS}" font-size="13" font-weight="700" fill="{DARK}">数据表 / 存储介质</text>')
    s.add(f'<text x="{label_x+14}" y="220" font-family="{FONT_MONO}" font-size="10.2" fill="{OLIVE}">主键 / 作用定位</text>')
    s.add(f'<text x="{label_x+label_w-16}" y="248" font-family="{FONT_SANS}" font-size="11" font-weight="700" fill="{ORANGE}" text-anchor="end">权威写入方 ▸</text>')

    for start_c, span, snum, sname, _ in stage_groups:
        gx = grid_x + start_c * col_w + 2
        gw = span * col_w - 4
        s.add(f'<rect x="{gx}" y="168" width="{gw}" height="26" rx="3" fill="{DARK}"/>')
        s.add(f'<rect x="{gx+6}" y="172" width="24" height="18" rx="2.5" fill="{LIME}"/>')
        s.add(f'<text x="{gx+18}" y="184.5" font-family="{FONT_MONO}" font-size="10.5" font-weight="700" fill="{DARK}" text-anchor="middle">{snum}</text>')
        s.add(f'<text x="{gx+38}" y="185.5" font-family="{FONT_SANS}" font-size="12" font-weight="700" fill="{WHITE}">{esc(sname)}</text>')

    # 12 Workflow columns (y=198..262)
    cols = [
        ("上传受理", "POST /intakes", "HTTP", False),
        ("预解析/门禁/判重", "intake_worker", "ASYNC", False),
        ("归档/换版/撤稿", "paper_service", "ATOMIC", False),
        ("MinerU 提取", "extractions", "ASYNC", False),
        ("英文成卡/锚点", "ensure_en_card", "ASYNC", False),
        ("批量局部修复", "repair_card(ids)", "≤2 ROUNDS", False),
        ("按段联合/增量", "reconcile/block", "ASYNC", False),
        ("按段人工裁决", "POST /reviews", "HTTP", False),
        ("按卡准备与发布", "publish_card_index", "A5 跨库发布", True),
        ("失效与延迟 GC", "collect_garbage", "A6 共享守卫", True),
        ("筛选/检索/问答", "POST /search", "HTTP", False),
        ("按需双语阅读", "GET /papers/card", "HTTP", False),
    ]
    for ci, (cname, csub, ctag, highlight) in enumerate(cols):
        cx = grid_x + ci * col_w + 2
        cw = col_w - 4
        bg = ORANGE_TINT if highlight else CARD_BG
        bd = ORANGE if highlight else OLIVE
        s.add(f'<rect x="{cx}" y="198" width="{cw}" height="64" rx="3.5" fill="{bg}" stroke="{bd}" stroke-width="{1.5 if highlight else 1.0}"/>')
        bfill = ORANGE if (highlight or ctag == "HTTP") else (DARK if ctag in ("ATOMIC", "≤2 ROUNDS") else OLIVE)
        bink = LIME if bfill == DARK else WHITE
        bw = min(cw - 10, text_width(ctag, 9.2, mono=(not highlight)) + 14)
        bx = cx + (cw - bw) / 2
        s.add(f'<rect x="{bx:.1f}" y="203" width="{bw:.1f}" height="16" rx="2.5" fill="{bfill}"/>')
        s.add(f'<text x="{cx+cw/2:.1f}" y="214.2" font-family="{FONT_SANS if highlight else FONT_MONO}" font-size="9.2" font-weight="700" fill="{bink}" text-anchor="middle">{esc(ctag)}</text>')
        s.add(f'<text x="{cx+cw/2:.1f}" y="236" font-family="{FONT_SANS}" font-size="11.5" font-weight="700" fill="{DARK}" text-anchor="middle">{esc(cname)}</text>')
        s.add(f'<text x="{cx+cw/2:.1f}" y="253" font-family="{FONT_MONO}" font-size="9.0" fill="{OLIVE}" text-anchor="middle">{esc(csub)}</text>')

    # 17 Storage rows grouped into 3 physical storage zones
    # Each row: (id_or_label, is_table, key_hint, writer_badge, {col_idx: (op, micro_note)})
    zones = [
        (
            "ZONE A · SQLite 主库（14 张业务与索引映射表 · PRAGMA foreign_keys=ON, RESTRICT）",
            DARK,
            [
                ("projects", True, "PK project_id", "项目管理", {0: ("R", "验有效"), 10: ("R", "过滤")}),
                ("project_papers", True, "PK (project_id, paper_id)", "01 写", {2: ("C/U", "挂族根"), 10: ("R", "解当前版")}),
                ("intake", True, "PK id · 收件流水", "01 写", {0: ("C", "受理"), 1: ("U", "门禁/判重"), 2: ("U", "回填ID")}),
                ("papers", True, "PK paper_id · stage 单调", "01 主写", {1: ("R", "判重"), 2: ("C/U", "建/撤稿"), 3: ("S", "kw/ext"), 4: ("S", "dom/card"), 5: ("R", "验有效"), 6: ("S", "checked"), 7: ("R", "验有效"), 8: ("S", "indexed"), 9: ("R", "查失效"), 10: ("R", "实时滤"), 11: ("R", "实时滤")}),
                ("files", True, "PK file_id · 路径登记", "01/02 写", {1: ("R", "查哈希"), 2: ("C", "原件pdf"), 3: ("C", "派生文件"), 4: ("R", "读正文"), 5: ("R", "读版面"), 6: ("R", "取原文"), 7: ("R", "查PDF"), 8: ("R", "验hash"), 10: ("R", "验hash"), 11: ("R", "跳PDF")}),
                ("extractions", True, "PK id · 提取尝试", "02 写", {3: ("C/U", "ok/fail"), 4: ("R", "最新ok"), 5: ("R", "验提取"), 6: ("R", "验提取"), 8: ("R", "验提取"), 10: ("R", "验资格"), 11: ("R", "验有效")}),
                ("cards", True, "PK card_id · prev_id/repair_json", "02 写", {2: ("U", "停旧卡"), 4: ("C/U", "en ok"), 5: ("C/U", "批量换版"), 6: ("R", "读正文"), 7: ("R", "读整段"), 8: ("R", "切分/验"), 9: ("R", "查旧卡"), 10: ("R", "验ok"), 11: ("R", "读英文")}),
                ("anchors", True, "PK anchor_id · 含 source_text", "02建/03改", {4: ("C", "建锚点"), 5: ("C", "全换新号"), 6: ("U", "整段指针"), 7: ("U", "整段人工"), 8: ("R", "每段全过"), 10: ("R", "回出处"), 11: ("R", "共定位")}),
                ("checks", True, "PK id · (card,block) · reuse", "03 写", {5: ("R", "读fails"), 6: ("C", "llm/reuse"), 7: ("C", "人工记录")}),
                ("reviews", True, "PK review_id · (card,block)", "03 写", {2: ("U", "消待办"), 5: ("U", "替卡消单"), 6: ("C/U", "收齐开单"), 7: ("U", "原子裁决"), 8: ("R", "无pending"), 10: ("R", "验资格"), 11: ("R", "验有效")}),
                ("card_chunks", True, "PK chunk_id · anchor_ids", "04 写", {8: ("C", "单事务发"), 9: ("GC", "先删映射"), 10: ("R", "展候选"), 11: ("R", "验已发")}),
                ("card_vectors", True, "PK vector_id · 五项指纹", "04 写", {8: ("C/R", "复用/补"), 9: ("GC", "无引再删"), 10: ("R", "验空间")}),
                ("chat_log", True, "PK id · 不可变问答快照", "04 只增", {10: ("C", "写快照")}),
                ("failures", True, "PK id · 逻辑 module+ref", "01–04", {1: ("C/U", "intake"), 2: ("C/U", "intake"), 3: ("C/U", "extract"), 4: ("C/U", "cards"), 5: ("C/U", "rep/cmt"), 6: ("C/U", "card:blk"), 8: ("C/U", "update"), 9: ("C/U", "inv/gc")}),
            ],
        ),
        (
            "ZONE B · 独立向量库 vector_root/vectors.sqlite（第 15 张表 · sqlite-vec 虚拟表，跨库逻辑引用无外键）",
            ORANGE,
            [
                ("card_embeddings", True, "vec0 rowid · 复用本体", "04 写", {8: ("C/R", "先写本体"), 9: ("GC", "主库后删"), 10: ("R", "近邻召回")}),
            ],
        ),
        (
            "ZONE C · 文件系统与按需视图缓存（非数据库表 · 原件/派生文件与可丢弃中文视图）",
            OLIVE,
            [
                ("文件存储", False, "incoming / raw / extracted", "01/02 写", {0: ("C", "暂存"), 1: ("R", "轻读"), 2: ("C/GC", "归档清暂"), 3: ("C/GC", "写派生"), 4: ("R", "读md"), 5: ("R", "读版面"), 6: ("R", "读版面"), 7: ("R", "看PDF"), 11: ("R", "Range流")}),
                ("reading_cache", False, "key=(card_id, zh) 可丢弃", "04 缓存", {9: ("GC", "清旧版"), 11: ("C/R", "按需译")}),
            ],
        ),
    ]

    matrix_tables = [r[0] for _, _, rows in zones for r in rows if r[1]]
    if set(matrix_tables) != set(data_ids):
        raise ValueError(f"Data lineage table mismatch! missing={set(data_ids)-set(matrix_tables)}, extra={set(matrix_tables)-set(data_ids)}")

    # Subtle column vertical guides for A5 & A6 highlight columns
    for ci in (8, 9):
        cx = grid_x + ci * col_w + 2
        s.add(f'<rect x="{cx}" y="266" width="{col_w-4}" height="690" fill="{ORANGE}" opacity="0.045"/>')

    def draw_op_chip(cx: float, cy: float, op: str, note: str) -> None:
        if op == "C":
            bg, fg, bd = LIME, DARK, DARK
        elif op in ("U", "C/U"):
            bg, fg, bd = DARK, (LIME if op == "C/U" else WHITE), DARK
        elif op == "S":
            bg, fg, bd = LIME_TINT, DARK, DARK
        elif op == "C/R":
            bg, fg, bd = LIME_TINT, DARK, OLIVE
        elif op in ("GC", "C/GC"):
            bg, fg, bd = ORANGE, WHITE, DARK
        else:  # R
            bg, fg, bd = CANVAS, OLIVE, OLIVE
        cw = col_w - 14
        ch = 26
        x0 = cx - cw / 2
        y0 = cy - ch / 2
        s.add(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{cw:.1f}" height="{ch}" rx="3.5" fill="{bg}" stroke="{bd}" stroke-width="1.1"/>')
        if op == "C/U":
            s.add(f'<rect x="{x0:.1f}" y="{y0+3:.1f}" width="3.5" height="{ch-6}" rx="1" fill="{LIME}"/>')
        # Split op badge on left + micro note on right
        op_w = max(28, text_width(op, 9.6, mono=True) + 8)
        s.add(f'<text x="{x0 + 6 + op_w/2:.1f}" y="{cy+3.5:.1f}" font-family="{FONT_MONO}" font-size="9.8" font-weight="700" fill="{fg}" text-anchor="middle">{esc(op)}</text>')
        if note:
            nc = CHASSIS if bg == DARK else (WHITE if bg == ORANGE else (DARK if bg in (LIME, LIME_TINT) else OLIVE))
            s.add(f'<text x="{x0 + 10 + op_w:.1f}" y="{cy+3.4:.1f}" font-family="{FONT_SANS}" font-size="9.4" fill="{nc}">{esc(note)}</text>')

    ry = 268
    row_h = 35
    zone_h = 24
    for ztitle, zcol, rows in zones:
        s.add(f'<rect x="{label_x}" y="{ry}" width="{2026-label_x}" height="{zone_h}" rx="3" fill="{zcol}"/>')
        s.add(f'<text x="{label_x+12}" y="{ry+16}" font-family="{FONT_SANS}" font-size="11.2" font-weight="700" fill="{WHITE}">{esc(ztitle)}</text>')
        ry += zone_h + 3
        for idx, (rname, is_tbl, khint, writer, ops) in enumerate(rows):
            row_bg = WHITE if idx % 2 == 0 else CARD_BG
            s.add(f'<rect x="{label_x}" y="{ry}" width="{2026-label_x}" height="{row_h}" rx="2.5" fill="{row_bg}" stroke="{CHASSIS}" stroke-width="0.9"/>')
            # Row label
            fam = FONT_MONO if is_tbl else FONT_SANS
            s.add(f'<text x="{label_x+10}" y="{ry+15.5}" font-family="{fam}" font-size="11.8" font-weight="700" fill="{DARK}">{esc(rname)}</text>')
            s.add(f'<text x="{label_x+10}" y="{ry+29.5}" font-family="{FONT_MONO}" font-size="9.0" fill="{OLIVE}">{esc(khint)}</text>')
            # Single-writer badge
            ww = max(56, text_width(writer, 9.4) + 14)
            wx = label_x + label_w - 10 - ww
            wfill = DARK if ("04" in writer or "01 主" in writer) else (ORANGE if "03" in writer else OLIVE)
            wink = LIME if wfill == DARK else WHITE
            s.add(f'<rect x="{wx:.1f}" y="{ry+8}" width="{ww:.1f}" height="19" rx="3" fill="{wfill}"/>')
            s.add(f'<text x="{wx+ww/2:.1f}" y="{ry+21}" font-family="{FONT_SANS}" font-size="9.4" font-weight="700" fill="{wink}" text-anchor="middle">{esc(writer)}</text>')
            # Vertical column dividers & CRUD chips
            for ci in range(len(cols)):
                cx_left = grid_x + ci * col_w
                s.add(f'<line x1="{cx_left}" y1="{ry}" x2="{cx_left}" y2="{ry+row_h}" stroke="{CHASSIS}" stroke-width="0.8"/>')
                if ci in ops:
                    op, note = ops[ci]
                    draw_op_chip(cx_left + col_w / 2, ry + row_h / 2, op, note)
            ry += row_h + 1
        ry += 4

    # A5 & A6 Cross-store Invariant Callout Strip (y=966..1046)
    s.add(f'<rect x="54" y="966" width="974" height="78" rx="5" fill="{ORANGE_TINT}" stroke="{ORANGE}" stroke-width="1.5"/>')
    s.add(f'<rect x="66" y="977" width="118" height="20" rx="3" fill="{ORANGE}"/>')
    s.add(f'<text x="125" y="990.5" font-family="{FONT_SANS}" font-size="10.5" font-weight="700" fill="{WHITE}" text-anchor="middle">A5 跨库发布边界</text>')
    s.add(f'<text x="194" y="991" font-family="{FONT_SANS}" font-size="12" font-weight="700" fill="{DARK}">先准备向量本体与元数据，复查资格后单主库事务一次提交整卡 card_chunks</text>')
    s.add(f'<text x="66" y="1014" font-family="{FONT_SANS}" font-size="11.2" fill="{OLIVE}">主库与 vectors.sqlite 不假设跨库同时成功：仅写 6/10 块时不写 card_chunks、不暴露半张卡；未映射向量不可命中。</text>')
    s.add(f'<text x="66" y="1032" font-family="{FONT_SANS}" font-size="11.2" fill="{OLIVE}">按 card_id 互斥领取且复查租约与版本，v1 迟于 v2 完成直接丢弃；五项指纹一致复用原 vector_id，仅改出处算 0 个新向量。</text>')

    s.add(f'<rect x="1052" y="966" width="974" height="78" rx="5" fill="{LIME_TINT}" stroke="{DARK}" stroke-width="1.5"/>')
    s.add(f'<rect x="1064" y="977" width="118" height="20" rx="3" fill="{DARK}"/>')
    s.add(f'<text x="1123" y="990.5" font-family="{FONT_SANS}" font-size="10.5" font-weight="700" fill="{LIME}" text-anchor="middle">A6 共享向量守卫</text>')
    s.add(f'<text x="1192" y="991" font-family="{FONT_SANS}" font-size="12" font-weight="700" fill="{DARK}">查询即时排除失效卡；延迟 GC 先删映射，确认无保留引用与在途租约再删向量</text>')
    s.add(f'<text x="1064" y="1014" font-family="{FONT_SANS}" font-size="11.2" fill="{OLIVE}">新旧卡共享的 card_vectors / card_embeddings 绝不随旧卡误删；先删过期 card_chunks，再在主库删无引用 card_vectors，提交后再删 vec0 本体。</text>')
    s.add(f'<text x="1064" y="1032" font-family="{FONT_SANS}" font-size="11.2" fill="{OLIVE}">chat_log 与索引表零外键耦合，GC 不影响历史问答与出处回看；reading_cache 随旧版清理，换版/撤稿丢弃迟到译文。</text>')

    # =========================================================================
    # LOWER PANEL: 15-Table Core Foreign Key & Cross-Store Lineage (y=1076..1424)
    # =========================================================================
    ex, ey, ew, eh = 42, 1076, 1996, 354
    s.panel(ex, ey, ew, eh, "ER", "15 张表核心外键血缘与跨库引用条（无 index_builds）", f"VERIFIED {len(data_ids)} TABLES · {data_link_count} LINKS", DARK)

    # Track 1 (Top row, y=1142..1230): Core authoritative business lineage
    # projects | project_papers | intake | papers (self) | files | extractions | cards | anchors | checks | reviews
    def er_box(x: float, y: float, w: float, h: float, name: str, pk: str, kind: str = "normal", badge: str = "") -> None:
        s.node(x, y, w, h, name, [f"`{pk}`"], kind=kind, badge=badge, title_size=12.6, sub_size=9.4)

    # Upper track: y=1150, h=60 (extra breathing room below panel header y=1120)
    t1 = {
        "projects":       (64,   1150, 152, 60, "PK project_id", "normal", "08"),
        "project_papers": (254,  1150, 174, 60, "PK (proj, paper)", "normal", "01"),
        "intake":         (466,  1150, 150, 60, "PK id", "normal", "01"),
        "papers":         (658,  1150, 166, 60, "PK paper_id", "key", "KEY"),
        "files":          (868,  1150, 148, 60, "PK file_id", "normal", "01/02"),
        "extractions":    (1058, 1150, 162, 60, "PK id", "normal", "02"),
        "cards":          (1264, 1150, 162, 60, "PK card_id (en)", "key", "KEY"),
        "anchors":        (1468, 1150, 160, 60, "PK anchor_id", "normal", "02/03"),
        "checks":         (1670, 1150, 150, 60, "PK id", "normal", "03"),
        "reviews":        (1862, 1150, 152, 60, "PK review_id", "human", "03"),
    }
    for name, (x, y, w, h, pk, kind, b) in t1.items():
        er_box(x, y, w, h, name, pk, kind, b)

    # Track 1 horizontal FK edges (child -> target, matching topology.py)
    s.edge([(254, 1180), (216, 1180)], DARK, width=1.6, r=3)  # project_papers -> projects
    s.edge([(428, 1170), (446, 1170), (446, 1136), (710, 1136), (710, 1150)], DARK, width=1.5, r=4)  # project_papers -> papers (root)
    s.pill(580, 1136, "project_papers.paper_id (族根)", bg=CARD_BG, border=DARK, size=8.5, mono=True)
    s.edge([(466, 1192), (446, 1192), (446, 1226), (140, 1226), (140, 1210)], DARK, width=1.4, r=4)  # intake -> projects
    s.pill(296, 1226, "intake.project_id", bg=CARD_BG, border=OLIVE, size=8.5, mono=True)
    s.edge([(616, 1180), (658, 1180)], DARK, width=1.6, r=3)  # intake -> papers
    # papers self parent_id loop
    s.edge([(754, 1150), (754, 1134), (804, 1134), (804, 1150)], ORANGE, width=1.5, r=3)
    s.pill(780, 1134, "parent_id", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=8.3, mono=True)
    # files -> papers
    s.edge([(868, 1180), (824, 1180)], DARK, width=1.6, r=3)
    # extractions -> files & papers
    s.edge([(1058, 1168), (1016, 1168)], DARK, width=1.5, r=3)  # extractions -> files
    s.edge([(1016, 1192), (1058, 1192)], DARK, width=1.4, r=3)  # files -> extractions
    s.edge([(1139, 1150), (1139, 1134), (736, 1134), (736, 1150)], DARK, width=1.4, r=4)  # extractions -> papers
    # cards -> extractions, papers & self previous_card_id
    s.edge([(1264, 1180), (1220, 1180)], DARK, width=1.7, r=3)  # cards -> extractions
    s.edge([(1345, 1210), (1345, 1236), (741, 1236), (741, 1210)], DARK, width=1.4, r=4)  # cards -> papers
    s.pill(1044, 1236, "cards.paper_id", bg=CARD_BG, border=DARK, size=8.5, mono=True)
    s.edge([(1388, 1210), (1388, 1226), (1418, 1226), (1418, 1210)], ORANGE, width=1.4, r=3)  # cards self previous_card_id
    s.pill(1403, 1226, "prev_id", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=7.8, mono=True)
    # anchors -> cards, files, checks
    s.edge([(1468, 1180), (1426, 1180)], DARK, width=1.7, r=3)  # anchors -> cards
    s.edge([(1548, 1150), (1548, 1134), (942, 1134), (942, 1150)], DARK, width=1.4, r=4)  # anchors -> files
    s.pill(1248, 1134, "anchors.source_file_id", bg=CARD_BG, border=DARK, size=8.5, mono=True)
    s.edge([(1628, 1180), (1670, 1180)], DARK, width=1.5, r=3)  # anchors -> checks (current_check_id)
    # checks -> reviews, cards & self reused_from_check_id
    s.edge([(1820, 1180), (1862, 1180)], DARK, width=1.5, r=3)  # checks -> reviews
    s.edge([(1708, 1150), (1708, 1134), (1766, 1134), (1766, 1150)], ORANGE, width=1.4, r=3)  # checks self reused_from_check_id
    s.pill(1737, 1134, "reused_from", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=8.0, mono=True)
    s.edge([(1745, 1210), (1745, 1228), (1302, 1228), (1302, 1210)], DARK, width=1.4, r=4)  # checks -> cards
    s.pill(1530, 1228, "checks.card_id", bg=CARD_BG, border=DARK, size=8.4, mono=True)
    # reviews -> checks & cards
    s.edge([(1862, 1196), (1820, 1196)], DARK, width=1.5, r=3)  # reviews -> checks
    s.edge([(1938, 1210), (1938, 1244), (1280, 1244), (1280, 1210)], ORANGE, width=1.4, r=4)  # reviews -> cards
    s.pill(1620, 1244, "reviews.card_id", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=8.4, mono=True)

    # Track 2 (Bottom row, y=1268..1414): Incremental Vector Projection Box + Decoupled Snapshots & Failures
    s.add(f'<rect x="64" y="1268" width="1106" height="146" rx="5" fill="{LIME_TINT}" fill-opacity="0.55" stroke="{DARK}" stroke-width="1.6"/>')
    s.add(f'<rect x="76" y="1278" width="218" height="20" rx="3" fill="{DARK}"/>')
    s.add(f'<text x="185" y="1291.5" font-family="{FONT_SANS}" font-size="10.5" font-weight="700" fill="{LIME}" text-anchor="middle">按卡增量索引与共享向量血缘（04）</text>')
    s.add(f'<text x="306" y="1292" font-family="{FONT_SANS}" font-size="11" fill="{OLIVE}">已取消 index_builds：card_chunks 多对一复用 card_vectors，跨库逻辑引用 vec0 本体</text>')

    er_box(84,  1316, 224, 76, "card_chunks", "PK chunk_id · (card_id, seq)", "normal", "04 映射")
    er_box(436, 1316, 274, 76, "card_vectors", "PK vector_id · 五项唯一指纹", "key", "SHARED")
    er_box(876, 1316, 272, 76, "card_embeddings", "vec0 rowid · vectors.sqlite", "key_stable", "VEC0")
    # card_chunks -> cards (up to cards at x=1320)
    s.edge([(196, 1316), (196, 1254), (1320, 1254), (1320, 1210)], DARK, width=1.6, r=4)
    s.pill(654, 1254, "card_chunks.card_id → cards (单事务整卡发布)", bg=LIME, border=DARK, size=8.8, mono=True)
    # card_chunks -> card_vectors (vector_id, N:1)
    s.edge([(308, 1354), (436, 1354)], DARK, width=2.0, r=3)
    s.pill(372, 1334, "vector_id (N:1)", bg=LIME_TINT, border=DARK, size=8.6, mono=True)
    # card_vectors -> card_embeddings (vec_ref, 1:1 cross-store logical)
    s.edge([(710, 1354), (876, 1354)], ORANGE, dashed=True, width=2.0, r=3)
    s.pill(793, 1334, "vec_ref (跨库1:1)", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=8.6, mono=True)

    # Right boxes: Decoupled chat_log & logical failures
    s.add(f'<rect x="1194" y="1268" width="388" height="146" rx="5" fill="{CARD_BG}" stroke="{OLIVE}" stroke-width="1.4" stroke-dasharray="6 4"/>')
    s.add(f'<text x="1208" y="1290" font-family="{FONT_SANS}" font-size="11.2" font-weight="700" fill="{DARK}">独立不可变快照（零索引外键）</text>')
    er_box(1210, 1304, 356, 74, "chat_log", "PK id · answer_lang · retrieval JSON", "stable", "NO FK")
    s.add(f'<text x="1210" y="1398" font-family="{FONT_SANS}" font-size="10.2" fill="{OLIVE}">卡片替代或向量 GC 均不影响历史问答与出处回看</text>')

    s.add(f'<rect x="1604" y="1268" width="410" height="146" rx="5" fill="{ORANGE_TINT}" stroke="{ORANGE}" stroke-width="1.4" stroke-dasharray="6 4"/>')
    s.add(f'<text x="1618" y="1290" font-family="{FONT_SANS}" font-size="11.2" font-weight="700" fill="{ORANGE}">逻辑引用队列（不建数据库外键）</text>')
    er_box(1620, 1304, 378, 74, "failures", "PK id · (module, ref_id) 未解决唯一", "alert", "LOGICAL")
    s.add(f'<text x="{1620}" y="1398" font-family="{FONT_MONO}" font-size="9.4" fill="{DARK}">ref_id ⇢ intake / papers / cards(成卡·修复·核验·索引)</text>')

    # Footer legend
    fy = 1452 + 34
    lx = 32
    legend_chips = [
        (LIME, DARK, DARK, "C", "新建 / 整卡发布"),
        (DARK, WHITE, CHASSIS, "U", "状态更新 / 停用 / 取消"),
        (DARK, LIME, LIME, "C/U", "新建或更新"),
        (LIME_TINT, DARK, DARK, "S", "单向推进 stage / 回写派生"),
        (CANVAS, OLIVE, OLIVE, "R", "只读查询 / 资格复查"),
        (ORANGE, WHITE, ORANGE, "GC", "清理暂存 / 延迟回收"),
    ]
    for bg, fg, bd, code, lbl in legend_chips:
        cw = max(30, text_width(code, 9.8, mono=True) + 12)
        s.add(f'<rect x="{lx}" y="{fy-10}" width="{cw:.1f}" height="20" rx="3" fill="{bg}" stroke="{bd}" stroke-width="1.2"/>')
        s.add(f'<text x="{lx+cw/2:.1f}" y="{fy+3.5}" font-family="{FONT_MONO}" font-size="9.8" font-weight="700" fill="{fg}" text-anchor="middle">{esc(code)}</text>')
        s.add(f'<text x="{lx+cw+8:.1f}" y="{fy+4.5}" font-family="{FONT_SANS}" font-size="12" fill="{CHASSIS}">{esc(lbl)}</text>')
        lx += cw + 8 + text_width(lbl, 12) + 22
    s.add(
        f'<text x="{W-28}" y="{fy+4.5}" font-family="{FONT_MONO}" font-size="11.2" font-weight="700" fill="{LIME}" text-anchor="end">'
        f'VERIFIED {len(data_ids)} DATA TABLES ({data_link_count} LINKS) + 2 STORAGE LAYERS · KDL_需求接口 @ 65ff883</text>'
    )
    return s.render(), len(data_ids), data_link_count


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    out_overview = ASSETS / "project-flow-fsm-overview.svg"
    out_eng = ASSETS / "project-flow-fsm-engineering.svg"
    out_sm = ASSETS / "project-flow-state-machines.svg"
    out_lineage = ASSETS / "project-flow-data-lineage.svg"

    overview_svg = build_overview_fsm()
    eng_svg, n_nodes, n_links = build_engineering_fsm()
    sm_svg = build_state_machines()
    lineage_svg, n_tables, n_dlinks = build_data_lineage()

    # Enforce strict XML well-formedness before writing any SVG
    for name, payload in [
        (out_overview.name, overview_svg),
        (out_eng.name, eng_svg),
        (out_sm.name, sm_svg),
        (out_lineage.name, lineage_svg),
    ]:
        try:
            ET.fromstring(payload)
        except ET.ParseError as exc:
            raise SystemExit(f"Invalid XML in {name}: {exc}") from exc

    out_overview.write_text(overview_svg, encoding="utf-8")
    out_eng.write_text(eng_svg, encoding="utf-8")
    out_sm.write_text(sm_svg, encoding="utf-8")
    out_lineage.write_text(lineage_svg, encoding="utf-8")

    print(f"Generated {out_overview.name} ({out_overview.stat().st_size} bytes) [XML OK]")
    print(f"Generated {out_eng.name} ({out_eng.stat().st_size} bytes) [XML OK, VERIFIED {n_nodes} nodes, {n_links} links]")
    print(f"Generated {out_sm.name} ({out_sm.stat().st_size} bytes) [XML OK]")
    print(f"Generated {out_lineage.name} ({out_lineage.stat().st_size} bytes) [XML OK, VERIFIED {n_tables} tables, {n_dlinks} data links]")


if __name__ == "__main__":
    main()
