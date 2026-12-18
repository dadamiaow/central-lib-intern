"""now_utc() 的单元测试。见工程规范第 12 章:时间行为必须有测试。"""

from datetime import UTC, datetime

from clb.core.clock import now_utc


def test_now_utc_format() -> None:
    value = now_utc()

    # 用 strptime 而不是正则:既校验形状,又保证是真实日期(能拒绝 2026-02-30)。
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")

    # 时区哨兵:若实现误用了本地时间(UTC+8),偏差约 8 小时,远超 5 秒阈值。
    offset = abs(datetime.now(UTC) - parsed.replace(tzinfo=UTC))
    assert offset.total_seconds() < 5
