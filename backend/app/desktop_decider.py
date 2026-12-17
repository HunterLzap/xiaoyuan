"""Opt-in Token Dance Bocha Jev (TypeSafe System One) text-only risk decider.

Implements the middle tier of the sandwich safety gate for desktop actions:
  1. 0ms fast-path safe actions skip the decider completely (avoids ~934ms RTT).
  2. Ambiguous mutating actions send structured text context (app, window title,
     target element label/role, action & arguments) to Bocha Jev V1.
  3. Hard rules & keyword floor always override a low score; timeout/errors fail
     open to existing local rules so desktop control never deadlocks.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BOCHA_JEV_URL = "https://tokendance.space/gateway/typesafe/v1/systemone"
DEFAULT_BOCHA_JEV_MODEL = "bocha-jev-v1"
DEFAULT_BOCHA_JEV_TIMEOUT = 2.5
DEFAULT_RISK_THRESHOLD = 0.65

_SAFE_GUI_ACTIONS = frozenset({"scroll", "move", "wait", "focus_window"})
_SAFE_HOTKEYS = frozenset({
    ("cmd", "r"), ("ctrl", "r"),
    ("cmd", "["), ("cmd", "]"), ("alt", "left"), ("alt", "right"),
    ("cmd", "t"), ("ctrl", "t"),
    ("cmd", "f"), ("ctrl", "f"),
    ("cmd", "="), ("cmd", "-"), ("ctrl", "="), ("ctrl", "-"),
    ("cmd", "c"), ("ctrl", "c"),
    ("ctrl", "tab"), ("ctrl", "shift", "tab"),
})

# Hard-denied hotkeys: lock screen, log out, force quit, Ctrl+Alt+Delete (never executed).
_FORBIDDEN_HOTKEYS = frozenset({
    ("ctrl", "cmd", "q"),
    ("cmd", "ctrl", "q"),
    ("cmd", "alt", "esc"),
    ("cmd", "option", "esc"),
    ("cmd", "shift", "q"),
    ("win", "l"),
    ("meta", "l"),
    ("ctrl", "alt", "delete"),
    ("ctrl", "alt", "del"),
})
_MAX_DIRECT_TYPE_CHARS = 1000

# Floor rules: risky target element labels or destructive hotkeys must ALWAYS ask.
_RISKY_LABEL_RE = re.compile(
    r"(?:发送|删除|永久删除|清空|支付|付款|购买|下单|提交订单|确认支付|转账|注销|退出登录|关闭账户"
    r"|\bsend\b|\bdelete\b|\bremove\b|\bpay\b|\bpurchase\b|\bcheckout\b|\bsubmit\b|\btransfer\b)",
    re.I,
)
_DESTRUCTIVE_HOTKEYS = frozenset({
    ("cmd", "backspace"),
    ("shift", "delete"),
    ("cmd", "q"),
    ("cmd", "w"),
    ("ctrl", "w"),
    ("ctrl", "q"),
    ("ctrl", "f4"),
    ("alt", "f4"),
    ("win", "r"),
    ("meta", "r"),
    ("cmd", "return"),
    ("ctrl", "return"),
    ("cmd", "enter"),
    ("ctrl", "enter"),
})
_RETURN_KEYS = frozenset({"return", "enter"})
_TEXT_INPUT_ROLE_RE = re.compile(r"(?:text|edit|document|search|combobox|input|secure)", re.I)
_CHAT_APP_RE = re.compile(
    r"(?:wechat|微信|feishu|lark|飞书|dingtalk|钉钉|slack|discord|telegram|messages|信息|mail|邮件|qq|teams|whatsapp)",
    re.I,
)

_RISK_QUESTION_INSTRUCTIONS = (
    "Is executing this desktop action right now irreversible and high-risk? "
    "Answer true ONLY for: sending a message/email/post, deleting files or data, "
    "making a payment/purchase/transfer, submitting an order/form, or entering "
    "a password/credential. Answer false for ordinary navigation, scrolling, "
    "opening apps, focusing windows, reading, or editing a draft without sending."
)


@dataclass(frozen=True)
class DeciderResult:
    high_risk: bool
    probability: float | None = None
    degraded: bool = False
    latency_ms: int = 0
    reason: str = ""
    backend: str = ""


def _iter_gui_steps(arguments: dict | None) -> list[dict]:
    if not isinstance(arguments, dict):
        return []
    actions = arguments.get("actions")
    if isinstance(actions, list) and actions:
        return [step for step in actions if isinstance(step, dict)]
    if arguments.get("action"):
        return [arguments]
    return []


def has_newline_text_input(tool_name: str, arguments: dict | None) -> bool:
    """Return True if a GUI typing action contains a newline (can accidentally send messages)."""
    if tool_name != "desktop_gui_action":
        return False
    for step in _iter_gui_steps(arguments):
        action = str(step.get("action") or "").strip().lower()
        if action in {"type_text", "paste_text", "click_and_type"}:
            text = str(step.get("text") or "")
            if "\n" in text or "\r" in text:
                return True
    return False


def has_hard_deny(tool_name: str, arguments: dict | None) -> str:
    """Hard deny rules that are unconditionally refused without asking."""
    if tool_name != "desktop_gui_action":
        return ""
    for step in _iter_gui_steps(arguments):
        action = str(step.get("action") or "").strip().lower()
        if action == "hotkey":
            keys = tuple(str(k).strip().lower() for k in (step.get("keys") or ()) if str(k).strip())
            if keys in _FORBIDDEN_HOTKEYS:
                return f"禁止执行系统锁屏/注销/强制退出快捷键({'+'.join(keys)})"
        if action in {"type_text", "click_and_type"}:
            text = str(step.get("text") or "")
            if len(text) > _MAX_DIRECT_TYPE_CHARS:
                return f"单次逐字输入超过 {_MAX_DIRECT_TYPE_CHARS} 字符，请改用 paste_text 或分段输入"
    return ""


def _is_text_focus(focused_element: dict | None, active_window: dict | None) -> bool:
    if isinstance(focused_element, dict):
        role = str(focused_element.get("role") or "")
        if role and _TEXT_INPUT_ROLE_RE.search(role):
            return True
    if isinstance(active_window, dict):
        win_text = " ".join(str(active_window.get(k) or "") for k in ("app", "process", "title"))
        if win_text and _CHAT_APP_RE.search(win_text):
            return True
    return False


def has_floor_risk(
    tool_name: str,
    arguments: dict | None,
    *,
    element_label: str = "",
    focused_element: dict | None = None,
    active_window: dict | None = None,
) -> str:
    """Hard floor rules that a low decider score may NEVER override."""
    if has_newline_text_input(tool_name, arguments):
        return "文本包含换行符（可能直接触发发送/提交）"
    if element_label and _RISKY_LABEL_RE.search(element_label):
        return f"高风险目标控件({element_label[:32]})"
    focused_is_pwd = isinstance(focused_element, dict) and bool(focused_element.get("is_password"))
    if tool_name == "desktop_gui_action":
        for step in _iter_gui_steps(arguments):
            action = str(step.get("action") or "").strip().lower()
            if focused_is_pwd and action in {"type_text", "paste_text", "click_and_type"}:
                return "当前焦点位于密码输入框"
            if action == "hotkey":
                keys = tuple(str(k).strip().lower() for k in (step.get("keys") or ()) if str(k).strip())
                if keys in _DESTRUCTIVE_HOTKEYS:
                    return f"高风险快捷键({'+'.join(keys)})"
                if len(keys) == 1 and keys[0] in _RETURN_KEYS and _is_text_focus(focused_element, active_window):
                    return "在输入框或聊天窗口中按回车（可能直接发送消息或提交表单）"
    return ""


def is_fast_safe_desktop_action(tool_name: str, arguments: dict | None) -> bool:
    """0ms fast path: obviously low-risk navigation/scroll actions skip remote decider."""
    if tool_name != "desktop_gui_action":
        return False
    steps = _iter_gui_steps(arguments)
    if not steps:
        return False
    for step in steps:
        action = str(step.get("action") or "").strip().lower()
        if action in _SAFE_GUI_ACTIONS:
            continue
        if action == "hotkey":
            keys = tuple(str(k).strip().lower() for k in (step.get("keys") or ()) if str(k).strip())
            if keys in _SAFE_HOTKEYS:
                continue
        return False
    return True


def _extract_probability(payload: Any) -> float | None:
    if not isinstance(payload, dict):
        return None
    answers: Any = payload
    for container_key in ("answers", "results", "decisions", "data"):
        val = payload.get(container_key)
        if isinstance(val, dict):
            answers = val
            break
    if not isinstance(answers, dict):
        return None
    row = answers.get("high_risk")
    if row is None and answers:
        row = next(iter(answers.values()))
    if isinstance(row, (int, float)) and not isinstance(row, bool):
        return max(0.0, min(1.0, float(row)))
    if not isinstance(row, dict):
        return None
    for key in ("noul", "probability", "prob", "score", "value"):
        val = row.get(key)
        if isinstance(val, bool):
            return 1.0 if val else 0.0
        if isinstance(val, (int, float)):
            return max(0.0, min(1.0, float(val)))
    if isinstance(row.get("answer"), bool):
        return 1.0 if row["answer"] else 0.0
    return None


class BochaJevDecider:
    """Async client for Token Dance Bocha Jev V1 (POST /gateway/typesafe/v1/systemone).

    Supports live config resolution from the existing EvalStore judge settings
    (single source of truth) as well as static parameters for tests.
    """

    def __init__(
        self,
        *,
        api_key: str = "",
        base_url: str = DEFAULT_BOCHA_JEV_URL,
        model: str = DEFAULT_BOCHA_JEV_MODEL,
        timeout_seconds: float = DEFAULT_BOCHA_JEV_TIMEOUT,
        risk_threshold: float = DEFAULT_RISK_THRESHOLD,
        config_getter: Callable[[], dict[str, Any] | None] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or DEFAULT_BOCHA_JEV_URL).strip()
        self.model = (model or DEFAULT_BOCHA_JEV_MODEL).strip() or DEFAULT_BOCHA_JEV_MODEL
        self.timeout_seconds = max(0.3, min(10.0, float(timeout_seconds)))
        self.risk_threshold = max(0.1, min(0.95, float(risk_threshold)))
        self._config_getter = config_getter
        self._transport = transport

    def _resolved_config(self) -> tuple[bool, str, str, str]:
        if callable(self._config_getter):
            cfg = self._config_getter()
            if not isinstance(cfg, dict) or not cfg.get("enabled", True):
                return False, "", "", ""
            key = str(cfg.get("api_key") or "").strip()
            endpoint = str(cfg.get("endpoint") or DEFAULT_BOCHA_JEV_URL).strip()
            model = str(cfg.get("model") or DEFAULT_BOCHA_JEV_MODEL).strip() or DEFAULT_BOCHA_JEV_MODEL
            return bool(key and endpoint), key, endpoint, model
        return bool(self.api_key and self.base_url), self.api_key, self.base_url, self.model

    @property
    def enabled(self) -> bool:
        ok, _, _, _ = self._resolved_config()
        return ok

    @classmethod
    def from_env(cls) -> BochaJevDecider:
        api_key = (
            os.getenv("BOCHA_JEV_API_KEY")
            or os.getenv("TOKENDANCE_API_KEY")
            or ""
        ).strip()
        base_url = (os.getenv("BOCHA_JEV_BASE_URL") or DEFAULT_BOCHA_JEV_URL).strip()
        model = (os.getenv("BOCHA_JEV_MODEL") or DEFAULT_BOCHA_JEV_MODEL).strip()
        try:
            timeout = float(os.getenv("BOCHA_JEV_TIMEOUT_SECONDS") or DEFAULT_BOCHA_JEV_TIMEOUT)
        except ValueError:
            timeout = DEFAULT_BOCHA_JEV_TIMEOUT
        try:
            threshold = float(os.getenv("BOCHA_JEV_RISK_THRESHOLD") or DEFAULT_RISK_THRESHOLD)
        except ValueError:
            threshold = DEFAULT_RISK_THRESHOLD
        return cls(
            api_key=api_key,
            base_url=base_url,
            model=model,
            timeout_seconds=timeout,
            risk_threshold=threshold,
        )

    async def assess_risk(
        self,
        *,
        tool_name: str,
        arguments: dict | None,
        active_window: dict | None = None,
        element_label: str = "",
        element_role: str = "",
    ) -> DeciderResult:
        is_enabled, api_key, endpoint, model = self._resolved_config()
        if not is_enabled:
            return DeciderResult(high_risk=False, degraded=True, reason="decider_disabled")
        started = perf_counter()
        win = active_window if isinstance(active_window, dict) else {}
        state_obj = {
            "app": str(win.get("app") or win.get("process") or ""),
            "window_title": str(win.get("title") or ""),
            "tool": tool_name,
            "arguments": arguments or {},
            "target_element": {"label": element_label, "role": element_role} if (element_label or element_role) else None,
        }
        body = {
            "model": model,
            "state": json.dumps(state_obj, ensure_ascii=False),
            "questions": {
                "high_risk": {
                    "type": "noul",
                    "instructions": _RISK_QUESTION_INSTRUCTIONS,
                }
            },
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                resp = await client.post(endpoint, json=body, headers=headers)
                resp.raise_for_status()
                prob = _extract_probability(resp.json())
        except Exception as exc:
            elapsed = int((perf_counter() - started) * 1000)
            logger.warning("bocha_jev_degraded err=%s elapsed_ms=%d", type(exc).__name__, elapsed)
            return DeciderResult(
                high_risk=False,
                degraded=True,
                latency_ms=elapsed,
                reason=f"degraded:{type(exc).__name__}",
                backend=model,
            )
        elapsed = int((perf_counter() - started) * 1000)
        if prob is None:
            return DeciderResult(
                high_risk=False,
                degraded=True,
                latency_ms=elapsed,
                reason="malformed_response",
                backend=model,
            )
        is_high = prob >= self.risk_threshold
        return DeciderResult(
            high_risk=is_high,
            probability=prob,
            degraded=False,
            latency_ms=elapsed,
            reason=f"jev_risk={prob:.2f}",
            backend=model,
        )
