"""Zero-model-call instant fast path for common single-step desktop voice commands.

Matches unambiguous high-frequency commands (scroll, page, repeat scroll within 15s,
browser reload/back/forward/new tab/find/switch tab, undo, zoom, open app) and maps
them to standard desktop tool calls that still pass through ToolGateway safety checks.
Anything compound or ambiguous returns None so the full vision planner handles it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from time import monotonic

REPEAT_WINDOW_SECONDS = 15.0
DEFAULT_SCROLL_STEPS = 5
PAGE_SCROLL_STEPS = 14
MAX_SCROLL_STEPS = 30

_KNOWN_BROWSER_RE = re.compile(
    r"(safari|chrome|google\s*chrome|chromium|arc|edge|msedge|firefox|brave|opera|vivaldi|dia|comet|quark|夸克|浏览器)",
    re.I,
)

# Phrases with compound intent markers must always go to the full planner model.
_COMPOUND_RE = re.compile(
    r"(?:并且|然后|接着|顺便|之后|同时|再去|再帮|再把|并把|并打开|并搜索|并输入|帮我查|帮我找|帮我发|帮我写)"
    r"|\b(?:and|then|into|with|for|about|after|before|until)\b"
    r"|[,;，；！？!?]",
    re.I,
)

_POLITE_PREFIX_RE = re.compile(
    r"^(?:请|麻烦|帮我|给我|帮忙|把页面|把网页|把屏幕|现在|再稍微|稍微|一下)?\s*"
    r"(?:please\s+|can you\s+|could you\s+)?",
    re.I,
)
_TRAILING_FILLER_RE = re.compile(r"(?:吧|呀|啊|哦|呢|呗|[。！!.,]+)$")

_SCROLL_DOWN_RE = re.compile(
    r"^(?:往|向)?下(?:滚|滚动|滑|滑动|拉|翻)(?:动)?(?:一下|一点点|一点)?(?:\s*(\d{1,2})\s*(?:格|行|次|下)?)?$"
    r"|^scroll\s+down(?:\s+(\d{1,2}))?$",
    re.I,
)
_SCROLL_UP_RE = re.compile(
    r"^(?:往|向)?上(?:滚|滚动|滑|滑动|拉|翻)(?:动)?(?:一下|一点点|一点)?(?:\s*(\d{1,2})\s*(?:格|行|次|下)?)?$"
    r"|^scroll\s+up(?:\s+(\d{1,2}))?$",
    re.I,
)
_PAGE_DOWN_RE = re.compile(
    r"^(?:(?:往|向)?下翻(?:一|1)?页|翻(?:一|1)?页|下一页|page\s+down|scroll\s+down\s+(?:a\s+)?page)$",
    re.I,
)
_PAGE_UP_RE = re.compile(
    r"^(?:(?:往|向)?上翻(?:一|1)?页|上一页|page\s+up|scroll\s+up\s+(?:a\s+)?page)$",
    re.I,
)
_REPEAT_SCROLL_HALF_RE = re.compile(
    r"^(?:再来一点|再滚一点|再滑一点|再下一点|再上一点|a\s+little\s+more)$",
    re.I,
)
_REPEAT_SCROLL_SAME_RE = re.compile(
    r"^(?:继续滚|继续滑|再滚|再翻一页|再来一页|again|another\s+page|one\s+more\s+page)$",
    re.I,
)

_RELOAD_RE = re.compile(r"^(?:刷新(?:一下)?(?:当前)?(?:页面|网页)?(?:一下)?|重新加载|reload|refresh(?:\s+(?:the|this)\s+page)?)$", re.I)
_BACK_RE = re.compile(r"^(?:后退|返回上一页|网页后退|go\s+back)$", re.I)
_FORWARD_RE = re.compile(r"^(?:前进|网页前进|go\s+forward)$", re.I)
_NEW_TAB_RE = re.compile(r"^(?:新建(?:一个)?标签页?|开(?:个)?新标签页?|new\s+tab)$", re.I)
_FIND_RE = re.compile(r"^(?:页内查找|页面查找|打开查找(?:栏)?|find(?:\s+on\s+page)?)$", re.I)
_NEXT_TAB_RE = re.compile(r"^(?:切(?:换)?到?下一个标签页?|下一个标签页?|next\s+tab)$", re.I)
_PREV_TAB_RE = re.compile(r"^(?:切(?:换)?到?上一个标签页?|上一个标签页?|prev(?:ious)?\s+tab)$", re.I)
_UNDO_RE = re.compile(r"^(?:撤销|撤回上一步|undo)$", re.I)
_ZOOM_IN_RE = re.compile(r"^(?:放大(?:页面|网页)?|zoom\s+in)$", re.I)
_ZOOM_OUT_RE = re.compile(r"^(?:缩小(?:页面|网页)?|zoom\s+out)$", re.I)
_OPEN_APP_RE = re.compile(r"^(?:打开|启动|open)\s*([\u4e00-\u9fffA-Za-z0-9 ._+-]{1,32})$", re.I)

# Exclude phrases after "打开" that are actually task instructions rather than an app name.
_OPEN_NON_APP_RE = re.compile(
    r"(?:网页|网站|链接|文件|图片|视频|菜单|设置里|里面|里的|那个|这个|刚才|今天|昨天|帮我)",
    re.I,
)


@dataclass(frozen=True)
class InstantDesktopAction:
    tool_name: str
    arguments: dict
    reply_text: str
    kind: str


@dataclass
class _LastScroll:
    scroll_y: int
    at: float


def is_known_browser(active_window: dict | None) -> bool:
    if not isinstance(active_window, dict):
        return False
    combined = " ".join(
        str(active_window.get(k) or "") for k in ("app", "process", "bundle_id", "title")
    ).strip()
    return bool(combined and _KNOWN_BROWSER_RE.search(combined))


def _normalize_phrase(text: str) -> str:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw or len(raw) > 48:
        return ""
    if _COMPOUND_RE.search(raw):
        return ""
    cleaned = _POLITE_PREFIX_RE.sub("", raw).strip()
    cleaned = _TRAILING_FILLER_RE.sub("", cleaned).strip()
    return cleaned


class DesktopInstantMatcher:
    """Stateful per-session matcher for single-step instant desktop commands."""

    def __init__(self, *, clock=monotonic):
        self._clock = clock
        self._last_scroll: dict[str, _LastScroll] = {}

    def _modifier(self, os_name: str) -> str:
        return "cmd" if (os_name or "").strip().lower() in ("macos", "darwin", "mac") else "ctrl"

    def match(
        self,
        text: str,
        *,
        session_key: str = "default",
        os_name: str = "macos",
        active_window: dict | None = None,
    ) -> InstantDesktopAction | None:
        phrase = _normalize_phrase(text)
        if not phrase:
            return None
        now = float(self._clock())
        mod = self._modifier(os_name)
        is_mac = mod == "cmd"

        # 1. Scroll / page / repeat scroll
        m = _SCROLL_DOWN_RE.match(phrase)
        if m:
            raw_n = m.group(1) or m.group(2)
            steps = min(MAX_SCROLL_STEPS, max(1, int(raw_n))) if raw_n else DEFAULT_SCROLL_STEPS
            self._last_scroll[session_key] = _LastScroll(scroll_y=-steps, at=now)
            return InstantDesktopAction(
                "desktop_gui_action",
                {"action": "scroll", "scroll_y": -steps},
                "已往下滚动。",
                "scroll",
            )
        m = _SCROLL_UP_RE.match(phrase)
        if m:
            raw_n = m.group(1) or m.group(2)
            steps = min(MAX_SCROLL_STEPS, max(1, int(raw_n))) if raw_n else DEFAULT_SCROLL_STEPS
            self._last_scroll[session_key] = _LastScroll(scroll_y=steps, at=now)
            return InstantDesktopAction(
                "desktop_gui_action",
                {"action": "scroll", "scroll_y": steps},
                "已往上滚动。",
                "scroll",
            )
        if _PAGE_DOWN_RE.match(phrase):
            self._last_scroll[session_key] = _LastScroll(scroll_y=-PAGE_SCROLL_STEPS, at=now)
            return InstantDesktopAction(
                "desktop_gui_action",
                {"action": "scroll", "scroll_y": -PAGE_SCROLL_STEPS},
                "已向下翻一页。",
                "scroll",
            )
        if _PAGE_UP_RE.match(phrase):
            self._last_scroll[session_key] = _LastScroll(scroll_y=PAGE_SCROLL_STEPS, at=now)
            return InstantDesktopAction(
                "desktop_gui_action",
                {"action": "scroll", "scroll_y": PAGE_SCROLL_STEPS},
                "已向上翻一页。",
                "scroll",
            )
        if _REPEAT_SCROLL_HALF_RE.match(phrase):
            prev = self._last_scroll.get(session_key)
            if prev is not None and (now - prev.at) <= REPEAT_WINDOW_SECONDS:
                sign = 1 if prev.scroll_y > 0 else -1
                half = max(2, abs(prev.scroll_y) // 2) * sign
                self._last_scroll[session_key] = _LastScroll(scroll_y=prev.scroll_y, at=now)
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "scroll", "scroll_y": half},
                    "已继续滚动一点。",
                    "scroll_repeat",
                )
            return None
        if _REPEAT_SCROLL_SAME_RE.match(phrase):
            prev = self._last_scroll.get(session_key)
            if prev is not None and (now - prev.at) <= REPEAT_WINDOW_SECONDS:
                self._last_scroll[session_key] = _LastScroll(scroll_y=prev.scroll_y, at=now)
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "scroll", "scroll_y": prev.scroll_y},
                    "已继续滚动。",
                    "scroll_repeat",
                )
            return None

        # 2. Browser-only shortcuts (never fire in non-browser apps like editors/terminals)
        if is_known_browser(active_window):
            if _RELOAD_RE.match(phrase):
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "hotkey", "keys": [mod, "r"]},
                    "已刷新页面。",
                    "browser_shortcut",
                )
            if _BACK_RE.match(phrase):
                keys = ["cmd", "["] if is_mac else ["alt", "left"]
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "hotkey", "keys": keys},
                    "已返回上一页。",
                    "browser_shortcut",
                )
            if _FORWARD_RE.match(phrase):
                keys = ["cmd", "]"] if is_mac else ["alt", "right"]
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "hotkey", "keys": keys},
                    "已前进一页。",
                    "browser_shortcut",
                )
            if _NEW_TAB_RE.match(phrase):
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "hotkey", "keys": [mod, "t"]},
                    "已新建标签页。",
                    "browser_shortcut",
                )
            if _FIND_RE.match(phrase):
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "hotkey", "keys": [mod, "f"]},
                    "已打开页内查找。",
                    "browser_shortcut",
                )
            if _NEXT_TAB_RE.match(phrase):
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "hotkey", "keys": ["ctrl", "tab"]},
                    "已切换到下一个标签页。",
                    "browser_shortcut",
                )
            if _PREV_TAB_RE.match(phrase):
                return InstantDesktopAction(
                    "desktop_gui_action",
                    {"action": "hotkey", "keys": ["ctrl", "shift", "tab"]},
                    "已切换到上一个标签页。",
                    "browser_shortcut",
                )

        # 3. Universal shortcuts
        if _UNDO_RE.match(phrase):
            return InstantDesktopAction(
                "desktop_gui_action",
                {"action": "hotkey", "keys": [mod, "z"]},
                "已执行撤销。",
                "shortcut",
            )
        if _ZOOM_IN_RE.match(phrase):
            return InstantDesktopAction(
                "desktop_gui_action",
                {"action": "hotkey", "keys": [mod, "="]},
                "已放大视图。",
                "shortcut",
            )
        if _ZOOM_OUT_RE.match(phrase):
            return InstantDesktopAction(
                "desktop_gui_action",
                {"action": "hotkey", "keys": [mod, "-"]},
                "已缩小视图。",
                "shortcut",
            )

        # 4. Simple open <app>
        m = _OPEN_APP_RE.match(phrase)
        if m:
            target = m.group(1).strip()
            if target and not _OPEN_NON_APP_RE.search(target) and " " not in target:
                return InstantDesktopAction(
                    "desktop_open",
                    {"target": target, "kind": "app"},
                    f"已打开{target}。",
                    "open_app",
                )

        return None
