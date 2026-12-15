"""统一系统提示与本轮临时语境构造。

系统提示不含分钟级时间与动态 turn_state，保持跨分钟/跨轮字节级一致以复用 KV 前缀缓存；
当前时间与动态 turn_state 通过 build_turn_ephemeral_note 仅附加在发往模型的最新一条 user 消息上。
"""
from __future__ import annotations

from datetime import datetime

from .prompt_context import HONESTY_INSTRUCTION, now_context_line
from .speech_text import SPEECH_OUTPUT_INSTRUCTION
from .tool_dialogue import BUILTIN_TOOL_NAMES, build_tool_instructions


def build_turn_ephemeral_note(turn_state: str | None = None, *, now: datetime | None = None) -> str:
    """构造仅发给模型、不落盘的本轮时间与动态状态附注。"""
    parts = [now_context_line(now)]
    state = str(turn_state).strip() if turn_state else ""
    if state:
        parts.append(state)
    return "\n".join(parts)


def build_system_prompt(settings, channel="text", tool_names=None, turn_state=None,
                        assistant_prompt=None, compact=False, native_search: bool = False,
                        memory_block: str = "", skill_catalog_block: str = "") -> str:
    """拼一条静态可缓存的系统提示。

    channel: "voice" 追加语音朗读规范；"text" 追加简洁口语规范。
    tool_names: 本轮工具名称范围；按实际能力追加规则，空集合明确禁止工具调用。
    turn_state: 为兼容旧调用保留参数，不再拼入系统提示（改由 build_turn_ephemeral_note 注入）。
    assistant_prompt: 覆盖助手提示词（默认取 settings.system_prompt）。
    memory_block / skill_catalog_block: 相对稳定的长期记忆与技能目录区块，置于静态前缀末尾以最大化 KV 缓存命中。
    """
    parts = []
    compact = compact and channel == "text" and set(tool_names or ()) <= BUILTIN_TOOL_NAMES
    base = assistant_prompt if assistant_prompt is not None else (getattr(settings, "system_prompt", "") or "")
    if base:
        parts.append(base)
    profile = (getattr(settings, "agent_profile", "") or "").strip() if settings is not None else ""
    if profile:
        parts.append("\n个人工作档案与偏好：\n" + profile)
    parts.append(HONESTY_INSTRUCTION)
    if channel == "voice":
        parts.append(SPEECH_OUTPUT_INSTRUCTION)
    else:
        parts.append(
            "\n风格：用简洁自然的口语回答（2-4句），不要长篇大论、Emoji或冗长列表，除非要求长文或代码。"
        )
    parts.append(build_tool_instructions(tool_names, channel, compact=compact))
    if native_search:
        parts.append(
            "\n已开启内置联网搜索：实时公开信息直接检索并给出结果与时间；"
            "问天气未说明城市时直接反问城市；禁止只说“这就去查/稍等”就结束回复。"
        )
    if memory_block:
        parts.append(memory_block)
    if skill_catalog_block:
        parts.append(skill_catalog_block)
    return "".join(parts)
