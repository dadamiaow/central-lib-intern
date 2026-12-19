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
        if isinstance(block_id, str) and block_id and isinstance(text, str) and text.strip():
            # 保持 [block_id] 文本 的格式，模型只能引用这里出现的 block_id。
            lines.append(f"[{block_id}] {text}")
    return "\n\n".join(lines)


def build_card_prompt(
    layout: dict[str, Any],
    domains: list[str],
    *,
    lang: str = "zh",
) -> CardPrompt:
    """构造卡片生成的 system/user 提示词。"""
    domain_text = ", ".join(domains) if domains else "(无)"
    source_blocks = _format_blocks(layout)
    user = f"""目标语言：{lang}（本轮固定为中文 zh）。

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
2. quote 必须逐字出现在对应原文块中（保留原文的数字、单位、大小写与标点），不得改写、翻译、拼接跨块内容或省略到无法定位。
3. 数字证据（kind=number）必须给出 value（数值）和 unit（单位，按原文保留、不做换算）；assay、species 有则填，没有则省略或填 null。
4. 卡片段落按主题或论证组织，可以综合多个原文块；不要为了每个原文块单独拆段。同一段落引用多个原文块时，在 evidence 中给出多条证据，每条各自指定一个 source_block_id 和该块内的逐字 quote，不得把多个原文块的文字拼成一条 evidence。
5. 每个有具体数字或引用性结论的段落至少提供一条 evidence；纯概括段落可以用空数组 []。标题和 tldr 不输出 evidence。
6. 四节 background、methods、results、conclusion 必须全部出现且只出现这四节，每节至少包含一个 block。
7. tags 为 3–5 个自由标签；domain_tags 只能从上方允许的领域标签中选择，内容没有命中时输出 []。
8. 只输出 JSON 对象本身，不要输出任何额外说明或 Markdown 代码围栏。

以下为论文原文块（格式为 [block_id] 文本）：
{source_blocks}"""
    return CardPrompt(system=SYSTEM_PROMPT, user=user)
