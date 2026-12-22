"""卡片生成提示词 v1：把 layout.json 文本块交给模型，要求固定四节与逐字证据。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PROMPT_VERSION = "card_v1"

SYSTEM_PROMPT = """你是一名严谨的生物医学文献知识卡片撰写助手。
你的任务是把论文原文整理成结构化、按主题成段的中文知识卡片，并为每个有出处的陈述提供可核对的原文证据。
你只能依据用户提供的原文块写作，不得补充原文没有的信息，不得编造引文、数值或来源块编号。
必须严格输出一个 JSON 对象，不要输出 Markdown 代码块、解释或额外文字。
卡片正文用中文撰写，保留原文中的英文术语与缩写（如 TfR1、KD、EC50、SPR、BLI 等）。"""


@dataclass(frozen=True)
class CardPrompt:
    system: str
    user: str


def format_layout_blocks(layout: dict[str, Any]) -> str:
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
    source_blocks = format_layout_blocks(layout)
    user = f"""目标语言：{lang}（card_v1 当前只支持中文 zh）。

允许的领域标签（domain_tags 只能从中选择，可多选或留空）：
{domain_text}

输出必须是一个 JSON 对象，结构如下（字段名和层级必须一致）：
{{
  "title": "中文卡片标题",
  "tldr": "一句话中文摘要",
  "sections": {{
    "background": {{"blocks": [{{"text": "一个按主题组织的段落正文（通常 2–5 句，约 120–300 字）", "evidence": [EVIDENCE]}}]}},
    "methods": {{"blocks": [{{"text": "一个按主题组织的段落正文（通常 2–5 句，约 120–300 字）", "evidence": [EVIDENCE]}}]}},
    "results": {{"blocks": [{{"text": "一个按主题组织的段落正文（通常 2–5 句，约 120–300 字）", "evidence": [EVIDENCE]}}]}},
    "conclusion": {{"blocks": [{{"text": "一个按主题组织的段落正文（通常 2–5 句，约 120–300 字）", "evidence": [EVIDENCE]}}]}}
  }},
  "tags": ["自由标签1", "自由标签2", "自由标签3"],
  "domain_tags": ["从允许列表选择的领域标签"]
}}
其中 block.text 是一个可含多句的主题段落；block.evidence 按句子在正文中出现的顺序排列，每个承载事实、数字、条件或结论的句子恰好对应一条 evidence。不是一句一个 block，也不是一句挂多条 evidence。
其中 EVIDENCE 的格式：
- 文字证据：{{"kind": "text", "quote": "原文逐字片段", "source_block_id": "p1-b1"}}
- 数字证据：{{"kind": "number", "quote": "含该数字的原文逐字片段", "source_block_id": "p1-b1", "value": 12.3, "unit": "nM", "assay": "SPR", "species": "human"}}

硬性要求：
1. 只能引用下方原文块中出现的 source_block_id；找不到依据就不要写该证据。
2. quote 必须逐字出现在对应原文块中（保留原文的数字、单位、大小写与标点），不得改写、翻译、拼接跨块内容或省略到无法定位；quote 必须是原文块文本中的一个连续子串。原文块中的 LaTeX、上下标标签（如 <sup>...</sup>）和连字符也按块内文本原样复制，不要自行改写成排版后的公式。引文跨过标签时标签必须留在原位置：例如原文是 `MCODE)<sup>25</sup> uncovered`，不能删掉 <sup>25</sup> 后写成 `MCODE) uncovered`；原文中的异常断词或空格（如 `compensa tory`）也保持原样，或者改选不含这些符号/断词的短片段。不要顺手修正原文的缺失连字符、合并词或大小写：例如原文 `β-cellspecific`、`β-TfrciKO` 不能写成 `β-cell-specific`、`β-Tfrc-iKO`；若原文块从半句中间开始（如 `hyperglycemia peaking at 6-7 weeks...`），只引用块内实际存在的连续片段，不要补全块里没有的上文。
3. source_block_id 必须与 quote 实际所在的块一致。块后面的 (title)/(text)/(list) 只是解析器给出的类型提示，可能有误；标有“类型可疑”的块尤其要以块内文本为准。判断依据是 quote 是否逐字出现在该块文本中。填好 source_block_id 后要在该块文本中再次核对 quote 是否是连续子串，不要凭印象把引文挂到相邻块或错误编号的块。
4. 数字证据（kind=number）必须给出 value（数值）和 unit（单位，按原文保留、不做换算）；assay、species 有则填，没有则省略或填 null。
5. 段落粒度：每个 block 是一个按主题或论证组织的连贯段落，不是单句条目，也不是按原文块切分的摘录。通常一个 block 包含 2–5 句、正文总长度约 120–300 个字符（英文术语、数字和标点也计入，可略有浮动；原则上单块不超过约 400 字符）；四节合计通常 8–20 个 block。主题确实单一时允许少数段落更短；内容多时拆成两个同主题的 block，不要为了凑句数或字数硬拼无关主题，也不要写没有信息量的空话。段落可以综合多个原文块；不要为了每个原文块单独拆段，也不要把每句话单独拆成一个 block。同一段落引用多个原文块时，每个原文块对应的句子各给一条 evidence，每条各自指定一个 source_block_id 和该块内的逐字 quote，不得把多个原文块的文字拼成一条 evidence。
6. 一句一事实、一句一证：这里的“一句”指以句号、问号或感叹号（。！？）结束的完整句子，不要用逗号或分号把多个独立事实塞进同一句。在同一个段落内，一个句子只承载一个可核对的结论（同一结论的并列参数或同一方法的多个结果可留在一句），并配一条能直接支撑整句话的 evidence。比较、比值、相关性或因果本身是一个结论，保留在同一句中，由一条 evidence 覆盖两侧对象和方向；只有不同结论、不同条件、不同对象或分属不同原文块的独立事实，才拆成多句（仍放在同一主题段落内），每句分别配对应的 evidence。evidence 数组按其所支撑的句子在段落中出现的顺序排列；每个承载事实、数字、条件或结论的句子恰好对应一条 evidence，不要给同一句挂多条 evidence。拆句时各句选用能唯一覆盖本句的 quote，不要用同一条 quote 重复支撑多句。
7. 每条 evidence 必须对应所在段落正文中实际写出的一句话（以。！？结束的完整句子），并直接支撑该陈述；quote 必须同时覆盖这句话的关键对象、动作/方法/结论，以及句子中出现的样本/来源（如血浆 EVs）、组织或体液、物种/细胞系、时间点、剂量、对照和范围等限定，不能只引用样本名、对象名或半句话来支撑完整陈述。quote 不能以 to/and/of 等半句结尾截断；如果原文块本身在句中被截断、无法覆盖完整结论，不要用该块支撑这句话，改写句子使其只陈述 quote 能支持的内容，或换用完整的原文块。quote 缺少句子中的方法、处理、结论或任何限定时，改引能覆盖该陈述的完整片段，或改写/删除该句。正文没有依据的结论、数值或限定不要写；如果某句的事实或限定没有 quote 支持，必须改写或删除该句，不能只删除 evidence 而保留陈述。逐字可定位优先于覆盖更多细节：宁可少写一句或删掉次要细节，也不要输出在原块中找不到的 quote，或补全原文块里没有的文字。段落中不引入任何研究事实、数字、条件、比较、因果或结论的纯语篇衔接句可以不配 evidence，但必须并入含事实的段落，不能让整个 block 都没有 evidence。输出前逐条自检：每个有 evidence 的句子恰好一条 evidence、每条 evidence 都能对应一句完整正文，并确认无 evidence 的句子不含可核对信息。kind=number 的 value 和 unit 必须在段落正文中明确写出（例如正文写“25 mmol/L”，evidence 才能填 value=25、unit=mmol/L）。
8. 保留原文的条件、比较方向、比值分子/分母、相关性的两个对象与正负方向、因果和限定范围，不得压缩或改写成模糊说法。不要添加原文和 quote 中没有的“显著/明显/完全”等程度词或统计显著性限定；修饰语只修饰原文对应的对象，不能把局部限定扩大到并列成分。例如原文说“A 条件下为 X、B 条件下为 Y”，卡片必须分别写清；原文说“A/B 的比值与 C 呈正相关”，不能压缩成“A 与 C 比呈正相关”而丢掉分母 B；原文说 `normal body weight and non-fasting glucose levels`，不能写成“非空腹体重和血糖水平”。比较、比值、相关性和因果句是单句结论，按第 6 条一句一证处理。
9. 每个承载事实、数字、条件或结论的句子恰好提供一条 evidence；一条 evidence 不足以支撑时，按第 6 条拆成多句，不要给同一句挂多条 evidence。纯语篇衔接句的例外仅限第 7 条定义（不含研究对象、动作、条件、数字、比较、因果或结论）；不要用这个例外承载研究结论或背景事实，也不要输出没有任何 evidence 的 block。标题和 tldr 不输出 evidence。
10. 四节 background、methods、results、conclusion 必须全部出现且只出现这四节，每节至少包含一个 block。
11. tags 为 3–5 个自由标签；domain_tags 只能从上方允许的领域标签中选择，内容没有命中时输出 []。
12. 只输出 JSON 对象本身，不要输出任何额外说明或 Markdown 代码围栏。

以下为论文原文块（格式为 [block_id] (块类型) 文本；块类型来自解析器，仅供参考，可能不准确）：
{source_blocks}"""
    return CardPrompt(system=SYSTEM_PROMPT, user=user)
