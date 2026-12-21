"""卡片生成提示词 v1：把 layout.json 文本块交给模型，要求固定四节与逐字证据。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PROMPT_VERSION = "card_v1"

SYSTEM_PROMPT = """你是一名严谨的生物医学文献知识卡片撰写助手。
你的任务是把论文原文整理成结构化的中文知识卡片，并为每个有出处的段落提供可核对的原文证据。
你只能依据用户提供的原文块写作，不得补充原文没有的信息，不得编造引文、数值或来源块编号。
必须严格输出一个 JSON 对象，不要输出 Markdown 代码块、解释或额外文字。
卡片正文用中文撰写，保留原文中的英文术语与缩写（如 TfR1、KD、EC50、SPR、BLI 等）。"""


@dataclass(frozen=True)
class CardPrompt:
    system: str
    user: str


def _format_blocks(layout: dict[str, Any]) -> str:
    blocks = layout.get("blocks")
    if not isinstance(blocks, list):
        return ""
    lines: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        block_id = block.get("block_id")
        text = block.get("text")
        block_type = block.get("type")
        block_warning = block.get("type_warning")
        if isinstance(block_id, str) and block_id and isinstance(text, str) and text.strip():
            # 附带解析器块类型作为提示；模型必须按 quote 实际所在块引用，不能把类型当硬约束。
            type_label = block_type.strip() if isinstance(block_type, str) else ""
            if isinstance(block_warning, str) and block_warning.strip():
                type_label = f"{type_label}，类型可疑" if type_label else "类型可疑"
            type_tag = f" ({type_label})" if type_label else ""
            lines.append(f"[{block_id}]{type_tag} {text}")
    return "\n\n".join(lines)


def build_card_prompt(
    layout: dict[str, Any],
    domains: list[str],
    *,
    lang: str = "zh",
) -> CardPrompt:
    """构造卡片生成的 system/user 提示词。"""
    if lang != "zh":
        raise ValueError(f"card_v1 currently supports only zh cards, got lang={lang!r}")
    domain_text = ", ".join(domains) if domains else "(无)"
    source_blocks = _format_blocks(layout)
    user = f"""目标语言：{lang}（card_v1 当前只支持中文 zh）。

允许的领域标签（domain_tags 只能从中选择，可多选或留空）：
{domain_text}

输出必须是一个 JSON 对象，结构如下（字段名和层级必须一致）：
{{
  "title": "中文卡片标题",
  "tldr": "一句话中文摘要",
  "sections": {{
    "background": {{"blocks": [{{"text": "段落正文", "evidence": [EVIDENCE]}}]}},
    "methods": {{"blocks": [{{"text": "段落正文", "evidence": [EVIDENCE]}}]}},
    "results": {{"blocks": [{{"text": "段落正文", "evidence": [EVIDENCE]}}]}},
    "conclusion": {{"blocks": [{{"text": "段落正文", "evidence": [EVIDENCE]}}]}}
  }},
  "tags": ["自由标签1", "自由标签2", "自由标签3"],
  "domain_tags": ["从允许列表选择的领域标签"]
}}
其中 EVIDENCE 的格式：
- 文字证据：{{"kind": "text", "quote": "原文逐字片段", "source_block_id": "p1-b1"}}
- 数字证据：{{"kind": "number", "quote": "含该数字的原文逐字片段", "source_block_id": "p1-b1", "value": 12.3, "unit": "nM", "assay": "SPR", "species": "human"}}

硬性要求：
1. 只能引用下方原文块中出现的 source_block_id；找不到依据就不要写该证据。
2. quote 必须逐字出现在对应原文块中（保留原文的数字、单位、大小写与标点），不得改写、翻译、拼接跨块内容或省略到无法定位。原文块中的 LaTeX、上下标标签（如 <sup>...</sup>）和连字符也按块内文本原样复制，不要自行改写成排版后的公式；如果包含公式或标记的片段难以逐字复制，改选不含这些符号的短片段。
3. source_block_id 必须与 quote 实际所在的块一致。块后面的 (title)/(text)/(list) 只是解析器给出的类型提示，可能有误；标有“类型可疑”的块尤其要以块内文本为准。判断依据是 quote 是否逐字出现在该块文本中。不要仅因为类型标签不同就改选其他块，也不要把一个块的引文挂到另一个块。
4. 数字证据（kind=number）必须给出 value（数值）和 unit（单位，按原文保留、不做换算）；assay、species 有则填，没有则省略或填 null。
5. 卡片段落按主题或论证组织，可以综合多个原文块；不要为了每个原文块单独拆段。同一段落引用多个原文块时，在 evidence 中给出多条证据，每条各自指定一个 source_block_id 和该块内的逐字 quote，不得把多个原文块的文字拼成一条 evidence。
6. 一句一事实、一句一证：一句话只承载一个可核对的结论，并配一条能直接支撑整句话的 evidence。如果一句话包含多个独立事实、不同条件或分属不同原文块的陈述，拆成多句，每句分别配对应的 evidence；不要用一条混合多个事实的句子挂上只覆盖局部的多条证据。
7. 每条 evidence 必须对应所在段落正文中实际写出的一句话或明确子句，并直接支撑该陈述；quote 必须同时覆盖这句话的关键对象和动作/方法/结论，不能只引用样本名、对象名或半句话来支撑“对某样本进行了某分析/某处理”或“某因素导致某结果”等完整陈述；quote 缺少句子中的方法、处理或结论限定时，改引能覆盖该陈述的完整片段，或把句子改成 quote 确实支持的内容。正文没有提到的原文块、结论、数值或限定不要挂 evidence，宁可删除 evidence 或补写对应正文。输出前逐条自检 evidence 与正文是否一一对应。kind=number 的 value 和 unit 必须在段落正文中明确写出（例如正文写“25 mmol/L”，evidence 才能填 value=25、unit=mmol/L）。
8. 保留原文的条件、比较方向、比值分子/分母、相关性的两个对象与正负方向、因果和限定范围，不得压缩或改写成模糊说法。例如原文说“A 条件下为 X、B 条件下为 Y”，卡片必须分别写清；原文说“X/Y 比值与 Z 呈正相关”，不能写成“X 与 Z 比呈正相关”。
9. 每个有具体数字、条件或引用性结论的句子至少提供一条 evidence；需要多条证据支撑时，按第 6 条拆成多句，不要给同一句挂多条 evidence；纯概括内容可以用空数组 []。标题和 tldr 不输出 evidence。
10. 四节 background、methods、results、conclusion 必须全部出现且只出现这四节，每节至少包含一个 block。
11. tags 为 3–5 个自由标签；domain_tags 只能从上方允许的领域标签中选择，内容没有命中时输出 []。
12. 只输出 JSON 对象本身，不要输出任何额外说明或 Markdown 代码围栏。

以下为论文原文块（格式为 [block_id] (块类型) 文本；块类型来自解析器，仅供参考，可能不准确）：
{source_blocks}"""
    return CardPrompt(system=SYSTEM_PROMPT, user=user)
