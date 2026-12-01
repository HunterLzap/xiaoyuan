"""会话实时语境：把服务器当前北京时间与“无实时数据不编造”的诚实规则注入系统提示。

每次构造系统提示时调用，日期时间按当下实时计算，不写死。
中国无夏令时，用固定 UTC+8，不依赖 zoneinfo/tzdata。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

_BEIJING = timezone(timedelta(hours=8))
_WEEKDAYS = "一二三四五六日"  # Monday=0 .. Sunday=6

# 没有实时数据来源时的诚实约束。
HONESTY_INSTRUCTION = (
    "\n规则：时效事实仅依据本轮有效工具或联网结果并注明时间，无依据则如实说明无法获取，不猜测。"
    "日期时间以本轮附加的当前北京时间为准。"
)


def beijing_now(now: datetime | None = None) -> datetime:
    return now.astimezone(_BEIJING) if now is not None else datetime.now(_BEIJING)


def now_context_line(now: datetime | None = None) -> str:
    moment = beijing_now(now)
    weekday = _WEEKDAYS[moment.weekday()]
    return (f"现在是北京时间{moment.year}年{moment.month}月{moment.day}日 "
            f"星期{weekday} {moment.hour:02d}:{moment.minute:02d}。")


def context_instruction(now: datetime | None = None) -> str:
    """静态诚实规则，供系统提示拼接（不含分钟级时间，确保 KV 前缀可复用）。"""
    return HONESTY_INSTRUCTION
