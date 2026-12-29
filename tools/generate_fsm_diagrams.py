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
        "01–04 主链状态流转、人工干预节点与三大跨阶段回路  ·  正式基线与待评审提案已显著标注",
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
    s.panel(sx[3], py, sw, ph, "04", "索引与使用", "ACTIVE SNAPSHOT", LIME)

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
    s.node(84, 622, 360, 88, "人工改判 needs_review", ["仅弱线索命中，不进 failures", "FR-106 重跑起点待评审"], kind="human", badge="HUMAN", code_id="POST .../decision")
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
    s.node(548, 376, 360, 108, "英文主卡与证据锚点", ["schema=2 固定五节 · 证据覆盖检查", "零锚点 / 关键段缺证据禁止写 ok", "stage → carded · 并行交 03 与翻译"], kind="key", badge="KEY", code_id="persist_card()")
    s.edge([(728, 314), (728, 376)], DARK)
    s.pill(728, 345, "text_file_id + layout", bg=CANVAS, border=DARK, size=10, mono=True)
    s.node(548, 558, 360, 104, "中文译本翻译（独立支线）", ["仅读英文主卡，复用锚点与 source_hash", "失败只重试中文，不阻塞英文核验", "保存后独立通知 04 (zh_card_id 待评审)"], kind="dashed", badge="ASYNC", code_id="card_translation")
    s.edge([(728, 484), (728, 558)], OLIVE, dashed=True)
    s.pill(728, 521, "en · ok 并行翻译", fg=OLIVE, bg=CARD_BG, border=OLIVE, size=10)
    # Pending review strip in Stage 02
    s.add(f'<rect x="533" y="688" width="390" height="58" rx="4" fill="{ORANGE_TINT}" stroke="{ORANGE}" stroke-width="1.2" stroke-dasharray="5 3"/>')
    s.add(f'<rect x="545" y="698" width="54" height="17" rx="2.5" fill="{ORANGE}"/>')
    s.add(f'<text x="572" y="710" font-family="{FONT_SANS}" font-size="10" font-weight="700" fill="{WHITE}" text-anchor="middle">待评审</text>')
    s.add(f'<text x="607" y="711" font-family="{FONT_MONO}" font-size="10.5" font-weight="700" fill="{DARK}">anchors.card_text / source_text</text>')
    s.add(f'<text x="545" y="733" font-family="{FONT_SANS}" font-size="11" fill="{OLIVE}">不可变双侧快照列、修复链持久化计数及中文 ref_id 约定</text>')

    # Stage 03 nodes (slightly narrower on right so approved return loop stays strictly inside panel x=1407)
    s.node(1002, 224, 344, 84, "校验协调 reconcile", ["唯一幂等入口 · 不以 stage 作条件", "驱动待校验锚点 / 复核 / 交接 04"], badge="IDEMPOTENT", code_id="checks.reconcile_card()")
    s.node(1002, 364, 344, 102, "逐锚点 LLM 自动校验", ["完整句 vs 原文 · round_no 轮次保护", "丢弃迟到旧轮次 · 超时写 failures"], kind="key", badge="KEY", code_id="check_next_anchor()")
    s.edge([(1082, 308), (1082, 364)], DARK)
    s.pill(1046, 336, "extracted", bg=CANVAS, border=DARK, size=9.6, mono=True)
    s.edge([(1278, 364), (1278, 308)], DARK, dashed=True)
    s.pill(1312, 336, "pass → verified", fg=DARK, bg=LIME_TINT, border=DARK, size=9.4, mono=True)
    s.node(1002, 524, 344, 96, "人工复核工单 pending", ["uncertain 同事务写 check + 建单", "pending 期间暂停索引 · 原子裁决", "rejected 取消其余待办并触发修复"], kind="human", badge="HUMAN", code_id="GET/POST /reviews")
    s.edge([(1174, 466), (1174, 524)], ORANGE, dashed=True)
    s.pill(1174, 495, "uncertain 同事务建单", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.8)
    # approved return loop strictly inside Stage 03 panel (right edge 1407)
    s.edge([(1346, 572), (1380, 572), (1380, 286), (1346, 286)], DARK, dashed=True)
    s.pill(1372, 429, "approved", fg=DARK, bg=LIME_TINT, border=DARK, size=8.8, mono=True)
    # terminal node
    s.node(1002, 658, 344, 82, "转人工接管（终态）", ["V3 仍失败保留 disputed · 禁入索引", "不自动生成 V4 · 接管方式待评审"], kind="alert", badge="TERM", code_id="02 → 03 handoff")

    # Stage 04 nodes (cx=1656)
    s.node(1476, 224, 360, 86, "合并重建请求", ["持久化待重建脏标记 · 重启不丢失", "短窗口防抖 · 巡检差异补登"], badge="DIRTY FLAG", code_id="request_rebuild()")
    s.node(1476, 354, 360, 96, "全量构建快照 building", ["单飞重建（至多 1 个）· 分块 + vec0", "批次边界发现新触发即早停", "置 superseded，不写 failures"], badge="SINGLE-FLIGHT", code_id="indexing_worker")
    s.edge([(1656, 310), (1656, 354)], DARK)
    s.pill(1656, 332, "单飞领取", bg=CANVAS, border=DARK, size=9.8)
    s.node(1476, 494, 360, 100, "原子切换 active（稳态）", ["事务内复查脏标记 · 唯一 active", "自动收敛旧 indexing 失败 · stage → indexed", "提交后异步成对 GC 旧 vec0/映射/分块"], kind="key_stable", badge="ACTIVE", code_id="activate_build()")
    s.edge([(1656, 450), (1656, 494)], DARK)
    s.pill(1656, 472, "全部完成", bg=LIME_TINT, border=DARK, size=9.8)
    s.node(1476, 636, 360, 106, "筛选 / 检索 / 问答 / 阅读", ["空 query 独立列文献 · 多 seq 保留去重", "tokens 预算 · 引用强校验 · PDF 溯源", "拟增聚合/Range/回放等接口（待评审）"], kind="stable", badge="READ / QA", code_id="POST /api/v1/search")
    s.edge([(1656, 594), (1656, 636)], DARK)
    s.pill(1656, 615, "唯一 active", bg=LIME_TINT, border=DARK, size=9.6)

    # Cross-stage main handoff arrows (routed cleanly inside 34px gutters)
    # 01 -> 02
    s.edge([(444, 523), (496, 523), (496, 269), (548, 269)], DARK, width=2.2)
    s.pill(496, 396, "已归档当前版", bg=LIME, border=DARK, size=9.8)
    # 02 -> 03
    s.edge([(908, 424), (955, 424), (955, 262), (1002, 262)], DARK, width=2.2)
    s.pill(955, 343, "en · ok 交 03", bg=LIME, border=DARK, size=9.6)
    # 03 -> 04
    s.edge([(1346, 256), (1476, 256)], DARK, width=2.2)
    s.pill(1424, 240, "全 verified", bg=LIME, border=DARK, size=9.6)
    # 02 Chinese -> 04 request via dedicated highway below stages (y=792) — zero crossings!
    s.edge([(728, 662), (728, 678), (522, 678), (522, 792), (1424, 792), (1424, 286), (1476, 286)], OLIVE, dashed=True, width=1.8)
    s.pill(1088, 792, "中文译本保存 → card_update (ref_id=zh_card_id，英文未过不入索引 · 待评审)", fg=DARK, bg=CARD_BG, border=OLIVE, size=10.2)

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
    s.add(f'<text x="{bx[0]+30}" y="{by+171}" font-family="{FONT_SANS}" font-size="11.5" font-weight="700" fill="{DARK}">覆盖：intake / extractions / cards / checks / indexing（按 ref_id 幂等合并）</text>')
    s.add(f'<text x="{bx[0]+30}" y="{by+189}" font-family="{FONT_SANS}" font-size="11" fill="{OLIVE}">不包含：needs_review、人工复核工单 reviews、同步问答失败</text>')
    # Vertical connector stub up to stage 01
    s.edge([(264, 822), (264, 768)], ORANGE, dashed=True, width=1.6)

    # BUS-B: Local repair loop (03 -> 02 -> 03)
    s.panel(bx[1], by, bw, bh, "BUS-B", "局部修复回路 (03 → 02 → 03)", "≤ 2 ROUNDS", ORANGE)
    steps_b = [("fail / 驳回", "取消同卡待办"), ("核对原文", "纯定位仅修引"), ("读整节改单段", "只返回目标段"), ("替旧卡复校", "重建全部锚点")]
    for i, (t, sub) in enumerate(steps_b):
        nx = bx[1] + 18 + i * 141
        s.node(nx, by + 64, 124, 68, t, [sub], kind=("alert" if i == 0 else ("key" if i == 2 else "normal")), title_size=12.4, sub_size=10.0)
        if i < 3:
            s.edge([(nx + 124, by + 98), (nx + 141, by + 98)], DARK, width=1.6, r=2)
    s.add(f'<rect x="{bx[1]+18}" y="{by+150}" width="{bw-36}" height="48" rx="4" fill="{ORANGE_TINT}" stroke="{ORANGE}" stroke-width="1.1"/>')
    s.add(f'<text x="{bx[1]+30}" y="{by+171}" font-family="{FONT_SANS}" font-size="11.5" font-weight="700" fill="{DARK}">跨版本累计两轮：V1 → V2 → V3 仍失败则转人工，禁止自动生成 V4</text>')
    s.add(f'<text x="{bx[1]+30}" y="{by+189}" font-family="{FONT_SANS}" font-size="11" fill="{OLIVE}">技术重试不扣修复轮次  ·  待评审：修复链计数持久化与 03 补扫防重启</text>')
    # Vertical stub tying to Stage 03 terminal / Stage 02
    s.edge([(1192, 768), (1192, 822)], ORANGE, dashed=True, width=1.6)

    # BUS-C: Version change & retraction (01 -> 04)
    s.panel(bx[2], by, bw, bh, "BUS-C", "换版与全族撤稿总线 (01 → 04)", "ATOMIC + GC", LIME)
    steps_c = [("换版 / 撤稿", "全族撤稿无回退"), ("同事务停用", "旧双语卡+工单"), ("实时过滤", "列表/检索/阅读"), ("异步重建 GC", "切后删旧构建")]
    for i, (t, sub) in enumerate(steps_c):
        nx = bx[2] + 18 + i * 141
        s.node(nx, by + 64, 124, 68, t, [sub], kind=("alert" if i == 0 else ("key_stable" if i == 3 else "normal")), title_size=12.4, sub_size=10.0)
        if i < 3:
            s.edge([(nx + 124, by + 98), (nx + 141, by + 98)], DARK, width=1.6, r=2)
    s.add(f'<rect x="{bx[2]+18}" y="{by+150}" width="{bw-36}" height="48" rx="4" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1"/>')
    s.add(f'<text x="{bx[2]+30}" y="{by+171}" font-family="{FONT_SANS}" font-size="11.5" font-weight="700" fill="{DARK}">01 / 03 均不删除 active 分块或向量；切换新 active 后异步成对清理 vec0</text>')
    s.add(f'<text x="{bx[2]+30}" y="{by+189}" font-family="{FONT_SANS}" font-size="11" fill="{OLIVE}">协调入口：apply_paper_lifecycle_change()  ·  待评审：人工撤稿触发入口</text>')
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
        ("pending", "待评审提案"),
    ]:
        lx = s.legend_item_swatch(lx, fy, kind, lbl)
    s.add(
        f'<text x="{1920-28}" y="{fy+4.5}" font-family="{FONT_SANS}" font-size="12" fill="{CHASSIS}" text-anchor="end">'
        f'沙盘与静图不等于正式规则 · 基线 KDL_需求接口 @ 01cfc75</text>'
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
        "translate": (col_x[1], 666, nw, nh),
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
        "list":      (col_x[3], 1002, nw, nh),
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
        "retract":   ("文献族撤稿（入口待评审）", "`retracted_at · 人工标记`", "MANUAL", "alert"),
        "extract":   ("提取全文", "`MinerU · extract_paper()`", "ASYNC", "normal"),
        "generate":  ("生成英文主卡", "`DeepSeek · ensure_en_card()`", "KEY", "key"),
        "bind":      ("定位引用锚点", "`anchors.py · persist_card()`", "ASYNC", "normal"),
        "translate": ("生成中文译本", "`card_translation.translate_card()`", "ASYNC", "dashed"),
        "rewrite":   ("局部修复目标段", "`cards.repair_card(card_id,check_id)`", "ASYNC", "alert"),
        "handoff":   ("转人工处理（终态）", "`≤ 2 repairs · 待评审`", "TERM", "alert"),
        "reconcile": ("协调校验", "`checks.reconcile_card(card_id)`", "IDEMPOTENT", "normal"),
        "check":     ("校验锚点", "`DeepSeek · check_next_anchor()`", "KEY", "key"),
        "queue":     ("查看复核队列", "`GET /api/v1/reviews`", "HTTP", "human"),
        "decision":  ("提交复核决定", "`POST /api/v1/reviews/{id}/decision`", "HTTP", "human"),
        "eligible":  ("索引资格校验", "`indexing.is_indexable(card_id)`", "ASYNC", "normal"),
        "sweep":     ("定时补扫", "`workers/scheduler.py`", "ASYNC", "dashed"),
        "request":   ("登记重建请求", "`indexing.request_rebuild()`", "DIRTY FLAG", "normal"),
        "build":     ("构建全量快照", "`chunk_card() + vector_store`", "ASYNC", "normal"),
        "activate":  ("原子切换索引", "`activate_build() + cleanup GC`", "KEY", "key_stable"),
        "search":    ("检索与问答", "`POST /api/v1/search`", "HTTP", "normal"),
        "read":      ("阅读卡片与原件", "`GET /api/v1/cards/{card_id}`", "HTTP", "normal"),
        "list":      ("条件筛选列表", "`search/paper_search.py`", "HTTP", "normal"),
        "failure":   ("失败队列", "`GET /api/v1/failures`", "HTTP", "alert"),
        "retry":     ("重试任务", "`POST /api/v1/failures/{id}/retry`", "HTTP", "normal"),
    }

    s = SVG(
        2200,
        1540,
        f"CLB 全链路业务拓扑 · 工程对照版（{len(svc_ids)} 节点 / {len(svc_edges)} 条连线）",
        "与 tools/topology.py 严格对齐的完整 27 个服务节点与 43 条服务连线静态工程对照图。",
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
    e("lifecycle", "request", [R("lifecycle", 41), (484, 939), (484, 1196), (1606, 1196), (1606, 264), L("request", 66)], "request_rebuild(reason, paper_id)", (1048, 1196), color=ORANGE, width=1.7)

    # ---- 3. Col 2 internal (5 edges) ----
    e("extract", "generate", [B("extract"), T("generate")], "text_file_id", (c2x, 317))
    e("generate", "bind", [B("generate"), T("bind")], "evidence", (c2x, 473))
    e("bind", "translate", [B("bind"), T("translate")], "en · ok", (c2x, 629))
    e("rewrite", "bind", [L("rewrite", 28), (596, 860), (596, 560), L("bind", 50)], "persist_card", (596, 704), color=DARK, width=1.55, size=8.4)
    e("rewrite", "handoff", [B("rewrite"), T("handoff")], "2 repairs / no evidence", (c2x, 952), color=ORANGE)

    # ---- 4. Col 2 -> Col 3 / Col 4 (2 edges) ----
    e("bind", "reconcile", [R("bind", 34), (1002, 544), (1002, 239), L("reconcile", 41)], "reconcile_card", (1042, 294), width=2.0, pill_bg=LIME_TINT)
    e("translate", "request", [R("translate", 60), (982, 726), (982, 1168), (1584, 1168), (1584, 248), L("request", 50)], "card_update · ref_id=zh_id (待评审)", (1256, 1168), color=OLIVE, width=1.65)

    # ---- 5. Col 3 internal (7 edges) ----
    e("reconcile", "check", [B("reconcile", 110), T("check", 110)], "extracted", (col_x[2] + 110, 319))
    e("check", "reconcile", [T("check", 226), B("reconcile", 226)], "pass", (col_x[2] + 226, 319), color=DARK, pill_bg=LIME_TINT)
    e("check", "queue", [B("check"), T("queue")], "uncertain · atomic", (c3x, 479), color=ORANGE)
    e("queue", "decision", [B("queue"), T("decision")], "pending", (c3x, 639), color=ORANGE)
    e("decision", "reconcile", [R("decision", 22), (1492, 700), (1492, 224), R("reconcile", 26)], "approved", (1492, 476), color=DARK, pill_bg=LIME_TINT)
    e("reconcile", "eligible", [R("reconcile", 54), (1516, 252), (1516, 868), R("eligible", 26)], "verified", (1516, 616), width=1.9, pill_bg=LIME_TINT)
    e("sweep", "reconcile", [R("sweep", 41), (1544, 1043), (1544, 210), R("reconcile", 12)], "reconcile_card", (1544, 796), color=OLIVE)

    # ---- 6. Col 3 -> Col 2 repair edges (2 edges) ----
    e("check", "rewrite", [L("check", 50), (1034, 408), (1034, 858), R("rewrite", 26)], "fail · repair", (1034, 622), color=ORANGE, width=1.75, size=8.6)
    e("decision", "rewrite", [L("decision", 41), (1066, 719), (1066, 888), R("rewrite", 56)], "rejected · repair", (1040, 804), color=ORANGE, width=1.75, size=8.5)

    # ---- 7. Col 3 -> Col 4 (1 edge) ----
    e("eligible", "request", [R("eligible", 54), (1564, 896), (1564, 232), L("request", 34)], "is_indexable · card_update", (1558, 342), width=2.0, pill_bg=LIME_TINT)

    # ---- 8. Col 4 internal (5 edges) ----
    e("request", "build", [B("request"), T("build")], "request_rebuild", (c4x, 319))
    e("build", "activate", [B("build"), T("activate")], "building", (c4x, 479))
    e("activate", "search", [B("activate"), T("search")], "active", (c4x, 639), width=2.0, pill_bg=LIME_TINT)
    e("search", "read", [B("search"), T("read")], "citations.refs", (c4x, 801))
    e("search", "list", [R("search", 56), (2028, 734), (2028, 1043), R("list", 41)], "filters", (2028, 922), color=OLIVE)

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
        "展示 intake、papers、cards、anchors+reviews 与 index_builds 五大核心对象的状态迁移、守卫条件与终态边界。",
    )
    s.frame(
        "CLB 核心对象状态机汇总（FSM）",
        "覆盖 intake · papers · cards · anchors + reviews · index_builds 五大核心实体迁移、并发守卫与终态约束",
        "CLB // FSM-03 STATE MACHINES",
        "核心对象 FSM",
    )

    # Panel 01: intake (top-left)
    s.panel(44, 122, 900, 372, "01", "intake · 收件记录（查询推导态 state）", "不落库 · DERIVED", ORANGE)
    s.start_beacon(92, 232, "")
    s.edge([(103, 232), (144, 232)], DARK)
    s.node(144, 192, 260, 80, "processing", ["同步 202 已入队 · 解析中", "或门禁过/改判后待重跑"], badge="ACTIVE", code_id="state")
    s.edge([(404, 232), (558, 232)], DARK, width=2.2)
    s.pill(481, 214, "decision + paper_id", bg=LIME_TINT, border=DARK, size=9.2, mono=True)
    s.node(558, 190, 338, 84, "completed（稳态）", ["duplicate / create_version / create_paper", "且 paper_id 非空 · 已交接归档"], kind="stable", badge="DONE", code_id="state")

    s.node(144, 326, 330, 80, "needs_review", ["弱线索命中 · 不进入 failures", "人工改判后回落库 (FR-106 待评审)"], kind="human", badge="HUMAN", code_id="decision='needs_review'")
    s.node(558, 326, 338, 80, "failed", ["门禁未过/读取或补全失败 · decision=NULL", "写 failures(intake) · 自动重试≤3次"], kind="alert", badge="RETRY", code_id="failures(intake)")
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
    stages = [("identified", "01 建档"), ("archived", "01 归档"), ("extracted", "02 提取"), ("carded", "02 英文卡"), ("checked", "03 全核实"), ("indexed", "04 入索引")]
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
    s.add(f'<text x="1012" y="354" font-family="{FONT_MONO}" font-size="11.5" font-weight="700" fill="{ORANGE}">正交生命周期：文献族撤稿标记（retracted_at · 人工触发入口待评审）</text>')
    s.node(1018, 372, 240, 74, "正常有效", ["`retracted_at IS NULL`", "当前版可提取/核验/检索"], kind="normal", title_size=13.5, sub_size=10.2)
    s.edge([(1258, 409), (1446, 409)], ORANGE, width=2.2)
    s.pill(1352, 391, "人工撤稿（全族生效）", fg=ORANGE, bg=WHITE, border=ORANGE, size=9.8)
    s.node(1446, 372, 386, 74, "已撤稿（终态不回退）", ["retracted_at != NULL · 保留行与历史 stage", "同事务停双语卡+消单 · 查询立即过滤 · 通知 04"], kind="alert", badge="TERM", title_size=13.2, sub_size=10.0)

    # Panel 03: cards (mid-left)
    s.panel(44, 518, 900, 362, "03", "cards · 双语卡片版本（status）", "MAX 1 OK / LANG", LIME)
    s.start_beacon(92, 628, "")
    s.edge([(103, 628), (144, 628)], DARK)
    s.node(144, 588, 232, 80, "generating", ["英文 LLM 生成 / 局部修复", "或中文独立翻译中"], badge="RUNNING", code_id="status")
    s.edge([(376, 628), (528, 628)], DARK, width=2.2)
    s.pill(452, 610, "校验+定位成功", bg=LIME_TINT, border=DARK, size=9.8)
    s.node(528, 584, 368, 88, "ok（当前有效版）", ["部分唯一：(paper_id, lang) 至多 1 张", "同事务先置旧 ok → superseded"], kind="key", badge="KEY", code_id="status='ok'")

    s.node(144, 718, 300, 82, "failed", ["结构非法 / 必需证据缺失 / 零锚点", "写 failures(cards) · 不交 03"], kind="alert", badge="FAIL", code_id="status='failed'")
    s.node(528, 718, 368, 82, "superseded（已替代）", ["换版 / 全族撤稿 / 局部修复替旧版", "英文替代时旧中文译本连带 superseded"], kind="dashed", badge="RETIRED", code_id="status='superseded'")
    s.edge([(260, 668), (260, 718)], ORANGE, dashed=True)
    s.pill(200, 693, "校验/定位失败", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.4)
    s.edge([(712, 672), (712, 718)], ORANGE, dashed=True)
    s.pill(782, 695, "换版/撤稿/修复替代", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.4)

    s.add(f'<rect x="64" y="816" width="860" height="48" rx="4" fill="{ORANGE_TINT}" stroke="{ORANGE}" stroke-width="1.2"/>')
    s.add(f'<text x="78" y="838" font-family="{FONT_SANS}" font-size="11.5" font-weight="700" fill="{DARK}">局部修复跨版本上限 2 轮：V1 判错 → 修成 V2 → 修成 V3 → 仍失败转人工，禁止自动生成 V4</text>')
    s.add(f'<text x="78" y="855" font-family="{FONT_SANS}" font-size="10.8" fill="{OLIVE}">待评审：修复链计数持久化（链起点 / 已用轮次 / 触发 check_id）及中文卡独立通知约定</text>')

    # Panel 04: anchors + reviews (mid-right)
    s.panel(976, 518, 900, 362, "04", "anchors & reviews · 校验与人工复核联动", "ATOMIC TX", ORANGE)
    # Upper band: anchors.state
    s.add(f'<text x="998" y="576" font-family="{FONT_MONO}" font-size="11" font-weight="700" fill="{DARK}">anchors.state（仅随 current_check_id 更新 · round_no 防迟到）</text>')
    s.start_beacon(1008, 633, "")
    s.edge([(1019, 633), (1040, 633)], DARK)
    s.node(1040, 600, 198, 66, "extracted", ["`round_no = 1`", "待自动校验"], title_size=13.0, sub_size=9.8)
    s.node(1312, 600, 160, 66, "verified", ["通过 / 人工 approved"], kind="stable", badge="PASS", title_size=12.6, sub_size=9.6)
    s.node(1498, 600, 164, 66, "uncertain", ["暂停校验 · 开工单"], kind="human", badge="WAIT", title_size=12.6, sub_size=9.6)
    s.node(1688, 600, 164, 66, "disputed", ["fail / 驳回 → 02"], kind="alert", badge="FAIL", title_size=12.6, sub_size=9.6)
    s.edge([(1238, 633), (1312, 633)], DARK)
    s.pill(1275, 615, "pass", bg=LIME_TINT, border=DARK, size=9.2, mono=True)
    s.edge([(1140, 600), (1140, 588), (1580, 588), (1580, 600)], ORANGE, dashed=True, width=1.4, r=4)
    s.edge([(1140, 666), (1140, 678), (1770, 678), (1770, 666)], ORANGE, dashed=True, width=1.4, r=4)

    # Lower band: reviews.status
    s.add(f'<text x="998" y="707" font-family="{FONT_MONO}" font-size="11" font-weight="700" fill="{ORANGE}">reviews.status（同锚点至多 1 张 pending · 阻止索引）</text>')
    s.node(1018, 718, 224, 78, "pending", ["同事务写 uncertain+建单", "原子提交决策 (409 防重)"], kind="human", badge="PENDING", title_size=12.8, sub_size=9.5)
    s.node(1312, 718, 164, 78, "approved", ["补人工 pass → verified", "调 reconcile_card()"], kind="normal", title_size=12.6, sub_size=9.5)
    s.node(1498, 718, 168, 78, "rejected", ["补人工 fail → disputed", "取消余单 · 调局部修复"], kind="alert", title_size=12.6, sub_size=9.5)
    s.node(1688, 718, 164, 78, "cancelled", ["幂等 cancel_pending", "换版/撤稿/fail/替旧卡"], kind="dashed", title_size=12.6, sub_size=9.5)
    s.edge([(1242, 757), (1312, 757)], DARK)
    s.edge([(1580, 666), (1580, 690), (1130, 690), (1130, 718)], ORANGE, dashed=True, width=1.45, r=5)
    s.edge([(1130, 796), (1130, 807), (1582, 807), (1582, 796)], ORANGE, dashed=True, width=1.3, r=4)
    s.edge([(1210, 796), (1210, 817), (1770, 817), (1770, 796)], OLIVE, dashed=True, width=1.3, r=4)

    s.add(f'<rect x="996" y="828" width="860" height="36" rx="4" fill="{CANVAS}" stroke="{OLIVE}" stroke-width="1"/>')
    s.add(f'<text x="1010" y="850" font-family="{FONT_SANS}" font-size="11.2" font-weight="700" fill="{DARK}">交接条件：全 verified 且无 pending → checked → is_indexable() → 04   |   超时不写 checks · round_no++ 丢弃迟到</text>')

    # Panel 05: index_builds (full width bottom)
    s.panel(44, 904, 1832, 248, "05", "index_builds · 索引构建快照（status）", "UNIQUE ACTIVE · VEC0 GC", LIME)
    # Trigger box
    s.node(68, 982, 290, 128, "上游触发与防抖", ["card_update · version_change", "retraction · model_change", "initial · rebuild（持久化脏标记）", "短窗口防抖 · 巡检差异补登"], kind="dashed", badge="DIRTY FLAG", title_size=13.5, sub_size=10.3)
    s.edge([(358, 1046), (400, 1046)], DARK, width=1.8)
    s.start_beacon(412, 1046, "")
    s.edge([(423, 1046), (464, 1046)], DARK, width=1.9)
    # building
    s.node(464, 994, 278, 104, "building", ["单飞执行（至多 1 个）", "全量筛选可索引中英文卡", "分块 + 嵌入写 card_embeddings"], badge="BUILDING", code_id="status='building'", title_size=14, sub_size=10.3)
    # active
    s.edge([(742, 1046), (864, 1046)], DARK, width=2.3)
    s.pill(803, 1026, "无新触发", bg=LIME_TINT, border=DARK, size=9.8)
    s.node(864, 992, 314, 108, "active（唯一在线快照）", ["切换事务复查脏标记", "推进纳入文献 stage → indexed", "自动收敛旧 failures(indexing)"], kind="key_stable", badge="ACTIVE", code_id="status='active'", title_size=13.8, sub_size=10.2)
    # superseded
    s.edge([(1178, 1022), (1296, 1022)], DARK, width=2.0)
    s.pill(1237, 1004, "被新切替", bg=CANVAS, border=DARK, size=9.6)
    s.node(1296, 976, 250, 76, "superseded", ["旧构建退役 / 批次边界早停", "早停不写 failures"], kind="dashed", badge="RETIRED", title_size=13.2, sub_size=10.0)
    # early stop from building -> superseded
    s.edge([(603, 994), (603, 964), (1421, 964), (1421, 976)], OLIVE, dashed=True, width=1.6, r=5)
    s.pill(1012, 964, "批次边界 / 切换前发现更新触发 → 早停置 superseded（不记失败）", fg=DARK, bg=CARD_BG, border=OLIVE, size=9.6)
    # failed
    s.edge([(603, 1098), (603, 1122), (1296, 1122)], ORANGE, dashed=True, width=1.7, r=5)
    s.pill(946, 1122, "构建失败 / 超时 → 保留旧 active · 写 failures(indexing, ref_id=build_id)", fg=ORANGE, bg=ORANGE_TINT, border=ORANGE, size=9.6)
    s.node(1296, 1062, 250, 78, "failed", ["等待整包重试重建", "后续新 active 切后自动收敛"], kind="alert", badge="FAIL", title_size=13.2, sub_size=9.8)
    # GC box
    s.edge([(1546, 1014), (1592, 1014)], DARK, dashed=True, width=1.7)
    s.edge([(1546, 1101), (1592, 1101)], DARK, dashed=True, width=1.7)
    s.node(1592, 994, 260, 108, "异步成对清理 GC", ["`cleanup_obsolete_builds()`", "按 build_id 成对删除：", "card_embeddings (vec0)", "card_vectors + card_chunks"], kind="stable", badge="ASYNC GC", title_size=13.5, sub_size=10.0)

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
        ("dash", "异步 / 早停 / 清理"),
        ("orange_dash", "失败 / 驳回 / 撤稿"),
    ]:
        lx = s.legend_item_swatch(lx, fy, kind, lbl)
    s.add(
        f'<text x="{1920-28}" y="{fy+4.5}" font-family="{FONT_SANS}" font-size="12" fill="{CHASSIS}" text-anchor="end">'
        f'对齐 docs/data-design.md（15 张表）与 01–04 结构梳理 · 沙盘演示不等于正式规则</text>'
    )
    return s.render()


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    out_overview = ASSETS / "project-flow-fsm-overview.svg"
    out_eng = ASSETS / "project-flow-fsm-engineering.svg"
    out_sm = ASSETS / "project-flow-state-machines.svg"

    overview_svg = build_overview_fsm()
    eng_svg, n_nodes, n_links = build_engineering_fsm()
    sm_svg = build_state_machines()

    # Enforce strict XML well-formedness before writing any SVG
    for name, payload in [
        (out_overview.name, overview_svg),
        (out_eng.name, eng_svg),
        (out_sm.name, sm_svg),
    ]:
        try:
            ET.fromstring(payload)
        except ET.ParseError as exc:
            raise SystemExit(f"Invalid XML in {name}: {exc}") from exc

    out_overview.write_text(overview_svg, encoding="utf-8")
    out_eng.write_text(eng_svg, encoding="utf-8")
    out_sm.write_text(sm_svg, encoding="utf-8")

    print(f"Generated {out_overview.name} ({out_overview.stat().st_size} bytes) [XML OK]")
    print(f"Generated {out_eng.name} ({out_eng.stat().st_size} bytes) [XML OK, VERIFIED {n_nodes} nodes, {n_links} links]")
    print(f"Generated {out_sm.name} ({out_sm.stat().st_size} bytes) [XML OK]")


if __name__ == "__main__":
    main()
