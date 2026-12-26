"""纯控制意图解析与服务端直执辅助：音量、语速、音调与设备状态查询。"""
from __future__ import annotations

import json
import re

CONTROL_TOOLS = {"set_device_volume", "set_speech_rate", "set_speech_pitch", "get_device_status"}
MUTATING_CONTROL_TOOLS = CONTROL_TOOLS - {"get_device_status"}
CONTROL_COMPLETION = re.compile(
    r"(?:已经|已).{0,8}(?:调至|调到|调好|设置|设好|降低|提高|调整)|"
    r"(?:调至|调到|设置为).{0,12}(?:了|啦|好[了啦])"
)

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

_SUBJECTS = {
    "set_device_volume": r"音量|声音|volume",
    "set_speech_rate": r"语速|说话速度|speech.?rate",
    "set_speech_pitch": r"(?<!声)音调|音高|声调|pitch",
}
_STEP = {"set_device_volume": 10, "set_speech_rate": 0.1, "set_speech_pitch": 1.0}
_BOUNDS = {"set_device_volume": (0, 100), "set_speech_rate": (0.5, 2.0), "set_speech_pitch": (-8.0, 8.0)}
_ARG_NAMES = {"set_device_volume": "volume", "set_speech_rate": "rate", "set_speech_pitch": "pitch"}
_EXTREME = {
    "set_device_volume": (r"最大|拉满|满|全开|最大声|最高|最大音量", 100, r"最小|静音|最小声|最小音量", 0),
    "set_speech_rate": (r"最快", 2.0, r"最慢", 0.5),
    "set_speech_pitch": (r"最高", 8.0, r"最低", -8.0),
}
_UP = {
    "set_device_volume": r"大一点|大声|大点声|响|调高|调大|加大|高一点|升|大声点",
    "set_speech_rate": r"快一点|快些|加快|调快|快点",
    "set_speech_pitch": r"高一点|调高|升|高些",
}
_DOWN = {
    "set_device_volume": r"小一点|小声|小点声|轻一点|调低|调小|减小|低一点|降|小声点|太吵",
    "set_speech_rate": r"慢一点|慢些|减慢|调慢|慢点",
    "set_speech_pitch": r"低一点|调低|降|低些|低沉",
}
_QUERY = re.compile(r"多少|多大|当前|现在|读取|查询|状态|亮度")
_INTENT = re.compile(
    r"调|设|改|降|升|大一点|小一点|大点声|小点声|大声|小声|轻一点|响|"
    r"快一点|慢一点|快些|慢些|高一点|低一点|高些|低些|低沉|加大|减小|太吵|满|全开|静音|最大|最小"
)
_NEG_UP = (
    r"(?:不要|不用|无需|别|甭|不想)(?:再)?(?:太|这么|那么)?"
    r"(?:大声|大点声|响|大一点|调高|调大|加大|升|高一点|最大|拉满|满|全开|最响|最大声)"
)
_NEG_DOWN = (
    r"(?:不要|不用|无需|别|甭|不想)(?:再)?(?:太|这么|那么)?"
    r"(?:小声|小点声|小一点|轻一点|调低|调小|减小|降|低一点|静音|最小)"
)
_NON_CONTROL_INTENT_RE = re.compile(
    r"天气|气温|预报|降雨|下雨|下雪|带伞|穿衣|防晒|空气质量|"
    r"新闻|资讯|热搜|金价|股价|汇率|价格|百科|官网|最新消息|搜索|搜一下|查一下|"
    r"知识库|个人资料|文档|文件|m5|atoms3|esp32|gpio|引脚|接线|sdk|"
    r"打开|飞书|微信|企微|钉钉|电脑|桌面|屏幕|截图|浏览器|终端|命令行|剪贴板|"
    r"笑话|故事|翻译|计算|为什么|怎么|什么是",
    re.I,
)
_RESIDUAL_STRIP_RE = re.compile(
    r"(?:小[圆元源]|xiaoyuan|小?(?:塔|太)[菲妃]|小?菲|taffy|"
    r"说话速度|speech.?rate|音量|声音|语速|音调|音高|声调|pitch|volume|"
    r"设备|机器人|状态|亮度|"
    r"调到|调至|设成|设为|改成|调成|降到|升到|调高|调低|调大|调小|"
    r"加大|减小|加快|减慢|调快|调慢|调整|调节|设置|改变|"
    r"大一点|小一点|大点声|小点声|大声点|小声点|大声|小声|轻一点|"
    r"快一点|慢一点|快些|慢些|快点|慢点|高一点|低一点|高些|低些|低沉|响|"
    r"最大声|最小声|最大音量|最小音量|最大|最小|静音|拉满|全开|满|"
    r"多少|多大|当前|现在|目前|读取|查询|"
    r"百分之|半音|倍|太吵|太小|太大|太快|太慢|过高|过低|有点|稍微|"
    r"好不好|可以吗|好吗|行吗|谢谢|感谢|麻烦|帮我|给我|好的|"
    r"请|帮|把|将|给|我|你|一下|一点|一些|是|和|与|跟|再|还|也|都|就|的|了|吧|呀|啊|哦|嘛|啦|呢|"
    r"[-零〇一二两三四五六七八九十百点0-9.%％\s，,。；;！!？?、~～])+",
    re.I,
)


def control_request_tools(question, history=()):
    return {action["tool"] for action in control_plan(question, history)}


def _parse_number(token):
    token = (token or "").strip()
    if not token:
        return None
    if re.fullmatch(r"-?\d+(?:\.\d+)?", token):
        return float(token)
    if token in _CN_DIGITS:
        return float(_CN_DIGITS[token])
    total = num = 0
    seen = False
    for char in token:
        if char in _CN_DIGITS:
            num, seen = _CN_DIGITS[char], True
        elif char == "十":
            num, seen = (num or 1) * 10, True
            total += num
            num = 0
        elif char == "百":
            num, seen = (num or 1) * 100, True
            total += num
            num = 0
        else:
            return None
    return float(total + num) if seen else None


def _extract_number(text, subject_re):
    for match in re.finditer(subject_re, text):
        tail = text[match.end(): match.end() + 18]
        found = re.search(r"百分之\s*([零〇一二两三四五六七八九十百0-9]+)", tail)
        if found:
            value = _parse_number(found.group(1))
            if value is not None:
                return value
        found = re.search(r"([0-9]{1,3}(?:\.[0-9]+)?)\s*[%％]", tail)
        if found:
            value = _parse_number(found.group(1))
            if value is not None:
                return value
        found = re.search(
            r"(?:调到|调至|设成|设为|改成|调成|降到|升到)\s*(-?[零〇一二两三四五六七八九十百0-9]+(?:\.[0-9]+)?)",
            tail,
        )
        if found:
            value = _parse_number(found.group(1))
            if value is not None:
                return value
    return None


def _msg_role(message):
    return message.get("role") if isinstance(message, dict) else getattr(message, "role", None)


def _msg_content(message):
    if isinstance(message, dict):
        return message.get("content") or ""
    return getattr(message, "content", "") or ""


def _history_topic(history):
    for message in reversed(list(history or ())):
        if _msg_role(message) == "assistant":
            calls = message.get("tool_calls", []) if isinstance(message, dict) else getattr(message, "tool_calls", [])
            for call in reversed(calls):
                if call.get("tool_name") in _SUBJECTS and call.get("status") in ("ok", "error"):
                    return call["tool_name"]
        if _msg_role(message) != "user":
            continue
        content = _msg_content(message)
        topics = [
            (match.start(), tool)
            for tool, pattern in _SUBJECTS.items()
            for match in re.finditer(pattern, content, re.I)
        ]
        if topics and control_plan(content):
            return max(topics)[1]
        return None
    return None


def _neg_suppressed(text):
    suppressed = set()
    if re.search(_NEG_UP, text):
        suppressed.update(("up", "extreme_up"))
    if re.search(_NEG_DOWN, text):
        suppressed.update(("down", "extreme_down"))
    return suppressed


def _global_number(text):
    for pattern in (
        r"百分之\s*([零〇一二两三四五六七八九十百0-9]+)",
        r"([0-9]{1,3}(?:\.[0-9]+)?)\s*[%％]",
        r"(?:调到|调至|设成|设为|改成|调成|降到|升到)\s*(-?[零〇一二两三四五六七八九十百0-9]+(?:\.[0-9]+)?)",
    ):
        found = re.search(pattern, text)
        if found:
            value = _parse_number(found.group(1))
            if value is not None:
                return value
    bare = re.fullmatch(
        r"\s*(?:百分之\s*)?(-?[0-9零〇一二两三四五六七八九十百]+(?:\.[0-9]+)?)\s*[%％]?\s*[。.!！]?\s*",
        text,
    )
    return _parse_number(bare.group(1)) if bare else None


def control_plan(question, history=()):
    text = question or ""
    if re.search(
        r"(?:不要|不用|无需|别|甭|不想|不许).{0,12}(?:调|设|改|动|降|升|大声|小声|大一点|小一点|静音|拉满|全开|加快|减慢)",
        text,
    ):
        clauses = re.split(r"[，,。；;！!\n]|然后|但是|但|再把", text)
        if len(clauses) > 1:
            return [
                action
                for clause in clauses
                if clause.strip()
                for action in control_plan(clause, history)
            ]
        return []
    pitch_hit = bool(re.search(r"(?<!声)音调|音高|声调|pitch", text))
    rate_hit = bool(re.search(r"语速", text)) or (
        bool(re.search(r"快一点|慢一点|快些|慢些|快点|慢点|加快|减慢|调快|调慢", text)) and not pitch_hit
    )
    volume_core = bool(
        re.search(r"音量|声音|响|大声|小声|大点声|小点声|声大|声小|volume|轻一点|太吵|大声点|小声点", text)
    )
    volume_ambig = bool(re.search(r"大一点|小一点|调高|调低|调大|调小|加大|减小|高一点|低一点", text))
    volume_hit = volume_core or (volume_ambig and not pitch_hit and not rate_hit)
    number = _global_number(text)
    if not (pitch_hit or rate_hit or volume_hit):
        if number is not None or (
            re.search(r"调到|调至|设成|设为|改成|降到|升到|最大|最小|静音|满|全开", text)
            and re.search(r"最大|最小|静音|满|全开|几十|百分之多少|多少", text)
        ):
            topic = _history_topic(history)
            if topic == "set_speech_rate":
                rate_hit = True
            elif topic == "set_speech_pitch":
                pitch_hit = True
            elif topic or re.search(r"调到|调至|设成|设为|改成|降到|升到|最大|最小|静音|满|全开", text):
                volume_hit = True
    tools = []
    if pitch_hit:
        tools.append("set_speech_pitch")
    if rate_hit:
        tools.append("set_speech_rate")
    if volume_hit:
        tools.append("set_device_volume")
    if not tools:
        return []
    intent_text = re.sub("|".join(_SUBJECTS.values()), "", text, flags=re.I)
    has_intent = bool(
        _INTENT.search(intent_text)
        or _QUERY.search(intent_text)
        or number is not None
        or re.search(r"调到|调至|设成|设为|改成|最大|最小|静音|满|全开", intent_text)
    )
    if not has_intent:
        return []
    if _QUERY.search(text) and not re.search(
        r"调到|调至|设成|设为|改成|降|升|大一点|小一点|大点声|小点声|大声|小声|响|快一点|慢一点|加大|减小|太吵|静音|最大|最小|满|全开",
        text,
    ):
        return [{"tool": "get_device_status", "kind": "status"}]
    ambiguous = re.search(r"几十|百分之多少|多少|几", text)
    suppressed = _neg_suppressed(text)
    fallback = number if len(tools) == 1 else None
    plan = []
    for tool in tools:
        subject = _SUBJECTS.get(tool)
        value = _extract_number(text, subject) if subject else None
        if value is None and len(tools) == 1:
            value = fallback
        extreme = _EXTREME.get(tool)
        matched = False
        if extreme:
            up_re, up_val, down_re, down_val = extreme
            if re.search(up_re, text):
                matched = True
                if "extreme_up" not in suppressed:
                    plan.append({"tool": tool, "kind": "absolute", "value": up_val})
            elif re.search(down_re, text):
                matched = True
                if "extreme_down" not in suppressed:
                    plan.append({"tool": tool, "kind": "absolute", "value": down_val})
            if matched:
                continue
        if ambiguous:
            plan.append({"tool": tool, "kind": "clarify"})
            continue
        if value is not None:
            plan.append({"tool": tool, "kind": "absolute", "value": value})
            continue
        up_match = re.search(_UP.get(tool, r"a^"), text)
        down_match = re.search(_DOWN.get(tool, r"a^"), text)
        if up_match and "up" not in suppressed:
            plan.append({"tool": tool, "kind": "relative", "delta": _STEP[tool]})
            continue
        if down_match and "down" not in suppressed:
            plan.append({"tool": tool, "kind": "relative", "delta": -_STEP[tool]})
            continue
        if up_match or down_match:
            continue
        plan.append({"tool": tool, "kind": "clarify"})
    return plan


def explicit_control_actions(question, required=()):
    return [action for action in control_plan(question) if action["kind"] in ("absolute", "relative")]


def is_pure_control_command(question: str, history=()) -> list[dict] | None:
    """Return executable control plan iff the utterance is an unambiguous pure control command."""
    text = (question or "").strip()
    if not text or _NON_CONTROL_INTENT_RE.search(text):
        return None
    plan = control_plan(text, history)
    if not plan or any(action.get("kind") == "clarify" for action in plan):
        return None
    residual = _RESIDUAL_STRIP_RE.sub("", text).strip()
    if residual:
        return None
    return plan


def clarify_control_text(tool: str) -> str:
    return {
        "set_device_volume": "你想把音量调到多少？",
        "set_speech_rate": "你想把语速调到多少？",
        "set_speech_pitch": "你想把音调调到多少？",
    }.get(tool, "你想调到多少？")


def describe_control(tool, value, output):
    if isinstance(output, dict) and output.get("error"):
        return "没能完成（%s）。" % (output.get("message") or "执行失败")
    if tool == "set_device_volume":
        if isinstance(output, dict) and output.get("verified") is True:
            return "已把音量调到%s%%，设备回读确认。" % value
        return "已下发音量%s%%，但设备未回读确认。" % value
    if tool == "set_speech_rate":
        return "已把语速调到%s。" % value
    if tool == "set_speech_pitch":
        return "已把音调调到%s。" % value
    if tool == "get_device_status":
        if isinstance(output, dict):
            parts = []
            if isinstance(output.get("volume"), (int, float)):
                parts.append("音量%s%%" % output["volume"])
            if isinstance(output.get("brightness"), (int, float)):
                parts.append("亮度%s%%" % output["brightness"])
            if parts:
                return "现在" + "、".join(parts) + "。"
        return "设备没有报告当前音量。"
    return "已执行。"


def control_history(history):
    results = []
    for message in history:
        if message.role == "assistant":
            calls = [call for call in message.tool_calls if call.get("tool_name") in CONTROL_TOOLS]
            if calls or CONTROL_COMPLETION.search(message.content):
                results.append({
                    "turn_id": str(message.turn_id),
                    "calls": calls,
                    "note": "无工具记录的口头成功不能作执行依据。" if not calls else "这是历史调用，不能代替本轮执行。",
                })
    return json.dumps(results[-4:], ensure_ascii=False)


async def _current_control_value(tool: str, tool_context, settings, turn_id) -> float | None:
    if tool == "set_device_volume":
        for call in reversed(tool_context.calls):
            if call["tool_name"] == "get_device_status":
                response = call.get("response") or {}
                if (call["status"] == "ok" and isinstance(response, dict)
                        and response.get("verified") is True
                        and type(response.get("volume")) in (int, float)):
                    return float(response["volume"])
                return None
        call_id = "server_cur_%s" % turn_id.hex[:10]
        output = await tool_context.execute("get_device_status", "{}", call_id)
        if (isinstance(output, dict) and not output.get("error") and output.get("verified") is True
                and type(output.get("volume")) in (int, float)):
            return float(output["volume"])
        return None
    if tool == "set_speech_rate":
        return float(settings.tts_rate)
    if tool == "set_speech_pitch":
        return float(settings.tts_pitch)
    return None


async def execute_control_plan(plan: list[dict], tool_context, settings, turn_id) -> tuple[str | None, str]:
    """Execute a validated control_plan server-side and return (status, reply_text)."""
    if not plan:
        return None, ""
    for action in plan:
        if action["kind"] == "clarify":
            return "clarify", clarify_control_text(action["tool"])
    called = {call["tool_name"] for call in tool_context.calls}
    pending = [action for action in plan if action["tool"] not in called]
    if not pending:
        return None, ""
    texts: list[str] = []
    for index, action in enumerate(pending):
        tool = action["tool"]
        if action["kind"] == "status":
            call_id = "server_%s_%d" % (turn_id.hex[:10], index)
            output = await tool_context.execute("get_device_status", "{}", call_id)
            texts.append(describe_control("get_device_status", None, output))
            continue
        if action["kind"] == "relative":
            current = await _current_control_value(tool, tool_context, settings, turn_id)
            if current is None:
                return "fail", "设备没有返回当前值，请直接说调到多少。"
            value = current + action["delta"]
        else:
            value = action["value"]
        low, high = _BOUNDS[tool]
        value = max(low, min(high, value))
        value = int(round(value)) if tool == "set_device_volume" else round(float(value), 2)
        call_id = "server_%s_%d" % (turn_id.hex[:10], index)
        output = await tool_context.execute(tool, json.dumps({_ARG_NAMES[tool]: value}, ensure_ascii=False), call_id)
        texts.append(describe_control(tool, value, output))
    if not texts:
        return None, ""
    return "ok", " ".join(texts)
