"""论文推进管线：卡片生成 → 自动校验 → uncertain 局部修复。

正常入队（intake 后台处理）与人工重试（failures retry）共用本 module 的 advance
interface：
- ``advance_paper(paper_id)``：确保卡片 ok（复用同源 ok 卡）→ 校验未完成锚点 →
  修复 uncertain 锚点；
- ``advance_failure(module, ref_id)``：把卡片链的失败记录映射到对应目标
  （checks → 卡片；cards → 论文），再调用同一组推进步骤。

每一步幂等，失败由各步骤写入 ``failures``，不向后台线程抛出。``intake`` /
``extractions`` 的收件链与 ``index_builds`` 的重试由 ``retries`` 分派，不在此
module 内（避免依赖上游收件模块，保持依赖方向 intake → pipeline）。
"""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from clb.adapters.llm import LLMClient
from clb.config import Settings
from clb.db.models import Anchor, Card, Paper
from clb.domain import cards as cards_domain
from clb.domain import checks as checks_domain
from clb.domain.uncertain_repair import repair_uncertain_anchors

SessionFactory = sessionmaker[Session]


def advance_paper(
    session_factory: SessionFactory,
    settings: Settings,
    paper_id: str,
    llm: LLMClient,
) -> None:
    """把一篇论文从卡片阶段推进到当前可达到的状态（幂等）。

    1. 确保卡片与当前正文哈希一致（``cards.ensure_card``），复用已有 ok 卡；
    2. 校验 extracted 锚点（``checks.advance_checks``）；
    3. 尝试修复 uncertain 锚点（``repair_uncertain_anchors``）。
    卡片生成失败时只写 failures，不再继续校验/修复。
    """
    card_id = cards_domain.ensure_card(session_factory, settings, paper_id, llm)
    if card_id is None:
        return
    _advance_card(session_factory, settings, card_id, llm)


def _advance_card(
    session_factory: SessionFactory,
    settings: Settings,
    card_id: str,
    llm: LLMClient,
) -> None:
    """对一张已 ok 的卡片继续校验与 uncertain 修复（幂等）。"""
    checks_domain.advance_checks(session_factory, settings, card_id, llm)
    repair_uncertain_anchors(
        session_factory=session_factory,
        settings=settings,
        card_id=card_id,
        llm=llm,
    )


def advance_failure(
    session_factory: SessionFactory,
    settings: Settings,
    *,
    module: str,
    ref_id: str,
    llm: LLMClient,
) -> None:
    """按 failures.module + ref_id 解析卡片链目标并推进；其他模块不处理。

    - checks：ref_id 为 anchor_id 或 card_id，解析到 card 后做校验 + uncertain 修复；
    - cards：ref_id 为 card_id 或 paper_id，解析到 paper 后走 advance_paper。
    """
    if module == "checks":
        card_id = _card_id_for_check_failure(session_factory, ref_id)
        if card_id is not None:
            _advance_card(session_factory, settings, card_id, llm)
    elif module == "cards":
        paper_id = _paper_id_for_card_failure(session_factory, ref_id)
        if paper_id is not None:
            advance_paper(session_factory, settings, paper_id, llm)


def _card_id_for_check_failure(session_factory: SessionFactory, ref_id: str) -> str | None:
    with session_factory() as session:
        anchor = session.get(Anchor, ref_id)
        if anchor is not None:
            return anchor.card_id
        card = session.get(Card, ref_id)
        return card.card_id if card is not None else None


def _paper_id_for_card_failure(session_factory: SessionFactory, ref_id: str) -> str | None:
    with session_factory() as session:
        card = session.get(Card, ref_id)
        if card is not None:
            return card.paper_id
        paper = session.get(Paper, ref_id)
        return paper.paper_id if paper is not None else None
