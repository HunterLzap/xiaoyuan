"""WebSocket client connecting a personal Windows or macOS computer to Xiaoyuan Agent."""
from __future__ import annotations

import argparse
import asyncio
import base64
import inspect
import ipaddress
import json
import logging
import os
from pathlib import Path
import platform
import re
import socket
import ssl
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from .escape_watcher import DoubleEscWatcher
from .overlay import ScreenOverlayHUD
from .platform_base import (
    DesktopAdapter,
    DesktopRpcError,
    check_stop_flag,
    register_sensitive_path,
    sleep_interruptible,
)
from .som import (
    annotate_screenshot_som,
    generate_observation_id,
    is_privacy_window,
    prepare_som_elements,
    redact_password_fields,
)

logger = logging.getLogger("desktop_node")

_ACTING_LOCK_FILENAME = "desktop_node.lock"
_DEFAULT_CLIENT_CONFIG_PATH = Path.home() / ".xiaoyuan" / "desktop_client.json"
_SELF_APPROVAL_SAFETY_MARGIN = 16
_CLICK_ACTIONS = frozenset({"click", "double_click", "right_click", "click_and_type"})
_FOCUS_GEOMETRY_TOLERANCE = 8.0


def _default_acting_lock_path() -> Path:
    return Path.home() / ".xiaoyuan" / _ACTING_LOCK_FILENAME


def is_loopback_host(host: str | None) -> bool:
    clean = (host or "").strip().lower().strip("[]")
    if not clean:
        return False
    if clean == "localhost":
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def ensure_secure_ws_url(server: str) -> str:
    """Enforce `wss://` for any non-loopback desktop gateway URL."""
    raw = (server or "").strip()
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in {"ws", "wss"} or not parsed.netloc:
        raise RuntimeError(f"无效的桌面网关地址：{server}")
    if scheme == "ws" and not is_loopback_host(parsed.hostname):
        raise RuntimeError("跨网络桌面连接必须使用 wss:// 加密传输（仅本地回环地址允许 ws://）。")
    return raw


def _load_allow_unverified_privacy_capture(config_path: Path | None = None) -> bool:
    path = config_path or _DEFAULT_CLIENT_CONFIG_PATH
    try:
        if not path.is_file():
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return bool(data.get("allow_unverified_privacy_capture", False))
    except (OSError, ValueError, TypeError):
        return False
    return False


def acquire_acting_lock(lock_path: Path | None = None):
    """Ensure only one desktop_node instance controls this machine at a time."""
    path = lock_path or _default_acting_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fp = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        fp.close()
        raise RuntimeError(
            "本机已有另一个桌面操控节点正在运行，已拒绝重复启动以防止键鼠冲突。"
        ) from exc
    return fp


def release_acting_lock(fp) -> None:
    if fp is None:
        return
    try:
        if os.name == "nt":
            import msvcrt

            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        try:
            fp.close()
        except OSError:
            pass


def build_adapter() -> DesktopAdapter:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        from .platform_macos import MacOSDesktopAdapter

        return MacOSDesktopAdapter()
    if sys_name == "windows":
        from .platform_windows import WindowsDesktopAdapter

        return WindowsDesktopAdapter()
    raise RuntimeError(f"当前系统 {platform.system()} 暂不受支持；请使用 Windows 或 macOS。")


def default_node_id(os_name: str, host: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", host or "desktop").strip("-").lower() or "desktop"
    return f"{os_name}-{slug}"[:64]


def _redact_active_window_and_focus(shot: dict[str, Any]) -> bool:
    """Redact window title and focused value if the foreground window or focus is sensitive."""
    redacted = False
    active = shot.get("active_window")
    if isinstance(active, dict):
        app = str(active.get("app") or active.get("process") or "")
        title = str(active.get("title") or "")
        if is_privacy_window(app, title):
            sanitized_win = dict(active)
            sanitized_win["title"] = "[REDACTED]"
            shot["active_window"] = sanitized_win
            redacted = True
            focused = shot.get("focused_element")
            if isinstance(focused, dict):
                sanitized_focus = dict(focused)
                sanitized_focus["name"] = "[REDACTED]"
                sanitized_focus["value"] = ""
                shot["focused_element"] = sanitized_focus
    focused = shot.get("focused_element")
    if isinstance(focused, dict) and focused.get("is_password"):
        sanitized_focus = dict(focused)
        sanitized_focus["value"] = ""
        shot["focused_element"] = sanitized_focus
        redacted = True
    return redacted


def _capture_som_screenshot(
    adapter: DesktopAdapter,
    params: dict | None = None,
    *,
    allow_unverified_privacy_capture: bool | None = None,
    hud: ScreenOverlayHUD | None = None,
    config_path: Path | None = None,
) -> dict:
    opts = params or {}
    try:
        saved_hud = hud.suspend_for_capture() if hud is not None else None
    except RuntimeError as err:
        raise DesktopRpcError(
            "hud_hide_timeout",
            "截屏前等待桌面悬浮窗隐藏超时，为避免界面遮挡已中止本次截图。",
        ) from err
    try:
        shot = adapter.capture_screenshot(
            max_width=int(opts.get("max_width") or 1024),
            max_height=int(opts.get("max_height") or 640),
            quality=int(opts.get("quality") or 65),
        )
    finally:
        if hud is not None and saved_hud is not None:
            hud.restore_after_capture(saved_hud)

    pil_image = shot.pop("_pil_image", None) if isinstance(shot, dict) else None
    password_rects = shot.pop("password_rects", None) if isinstance(shot, dict) else None
    ui_tree_available = shot.pop("ui_tree_available", None) if isinstance(shot, dict) else None

    # Enumerate visible windows with capability tracking (Plan 3.0.5 Tier 2).
    privacy_rects: list[dict] = []
    raw_wins: list[Any] = []
    win_enum_ok = True
    checked_enum = getattr(adapter, "visible_windows_checked", None)
    if callable(checked_enum):
        try:
            checked_res: Any = checked_enum()
            raw_wins = list(checked_res[0] or ())
            win_enum_ok = bool(checked_res[1])
        except Exception:
            raw_wins, win_enum_ok = [], False
    else:
        list_wins = getattr(adapter, "visible_windows", None)
        if callable(list_wins):
            try:
                listed: Any = list_wins()
                raw_wins = list(listed or ())
            except Exception:
                raw_wins = []
                win_enum_ok = False
        else:
            raw_wins = []
            win_enum_ok = False

    for win in raw_wins:
        if isinstance(win, dict) and is_privacy_window(str(win.get("app") or ""), str(win.get("title") or "")):
            privacy_rects.append(win)

    ax_available = True
    if ui_tree_available is False:
        ax_available = False
    else:
        check_perms = getattr(adapter, "check_permissions", None)
        if callable(check_perms):
            try:
                perms = check_perms()
                if isinstance(perms, dict) and perms.get("accessibility") is False:
                    ax_available = False
            except Exception:
                ax_available = False

    privacy_capability_available = bool(win_enum_ok and ax_available)

    # Redact foreground window title & focused element value when sensitive.
    meta_redacted = _redact_active_window_and_focus(shot)

    img_w = int(shot.get("image_width") or shot.get("width") or 0)
    img_h = int(shot.get("image_height") or shot.get("height") or 0)
    scr_w = int(shot.get("screen_width") or 0)
    scr_h = int(shot.get("screen_height") or 0)
    all_masked_rects = [*(password_rects or ()), *privacy_rects]
    pixel_redacted = False

    # Tier 1 (unconditional hard block): password field or privacy window detected,
    # pixel masking MUST succeed or abort without sending raw/SoM image.
    if all_masked_rects and (shot.get("image_base64") or pil_image is not None):
        try:
            raw_bytes = b"" if pil_image is not None else base64.b64decode(shot["image_base64"])
            redacted_bytes, redacted_count, pil_image = redact_password_fields(
                raw_bytes,
                all_masked_rects,
                image_width=img_w,
                image_height=img_h,
                screen_width=scr_w,
                screen_height=scr_h,
                pil_image=pil_image,
                quality=int(opts.get("quality") or 65),
            )
            if redacted_count != len(all_masked_rects) or not redacted_bytes:
                raise RuntimeError(
                    f"privacy_mask_failed: redacted {redacted_count}/{len(all_masked_rects)} rects"
                )
            shot["image_base64"] = base64.b64encode(redacted_bytes).decode("ascii")
            pixel_redacted = True
            if password_rects:
                shot["password_fields_redacted"] = len(password_rects)
            if privacy_rects:
                shot["privacy_windows_redacted"] = len(privacy_rects)
        except Exception as err:
            logger.warning("privacy_mask_failed err=%s", type(err).__name__)
            raise DesktopRpcError(
                "privacy_mask_failed",
                "检测到密码框或隐私窗口，但本地隐私涂黑失败；为防敏感画面泄露已拒绝上传截图。",
            ) from None

    # Tier 2 (capability missing): missing AX/UIA or window enumeration.
    if not privacy_capability_available:
        allow_unverified = (
            bool(allow_unverified_privacy_capture)
            if allow_unverified_privacy_capture is not None
            else _load_allow_unverified_privacy_capture(config_path)
        )
        if not allow_unverified:
            raise DesktopRpcError(
                "privacy_guard_unavailable",
                "无法校验隐私窗口或密码框（缺少辅助功能权限或窗口枚举不可用），已默认拒绝上传截图。"
                "请先授予系统辅助功能权限，或在 ~/.xiaoyuan/desktop_client.json 中显式设置 "
                "allow_unverified_privacy_capture=true 后重试。",
            )
        privacy_guard_status = "unavailable"
    elif pixel_redacted or meta_redacted:
        privacy_guard_status = "redacted"
    else:
        privacy_guard_status = "ok"

    # Single authoritative SoM index table: clean -> filter masked rects -> truncate <=70 -> assign 0..N-1 ONCE.
    clean_elements = prepare_som_elements(
        shot.get("ui_elements"),
        masked_rects=all_masked_rects,
        max_elements=70,
    )
    shot["ui_elements"] = clean_elements
    shot["elements"] = clean_elements
    shot["observation_id"] = generate_observation_id()
    shot["privacy_guard_status"] = privacy_guard_status

    if opts.get("som", True) and (shot.get("image_base64") or pil_image is not None) and clean_elements:
        try:
            raw_bytes = b"" if pil_image is not None else base64.b64decode(shot["image_base64"])
            som_bytes, annotated = annotate_screenshot_som(
                raw_bytes,
                clean_elements,
                image_width=img_w,
                image_height=img_h,
                screen_width=scr_w,
                screen_height=scr_h,
                pil_image=pil_image,
            )
            if annotated:
                shot["som_image_base64"] = base64.b64encode(som_bytes).decode("ascii")
                shot["som_mime_type"] = "image/jpeg"
                shot["som_annotated"] = True
        except Exception as err:
            logger.debug("som_annotate_skipped err=%s", type(err).__name__)
    return shot


def _attach_after_screenshot(
    adapter: DesktopAdapter,
    result: dict,
    params: dict,
    settle_seconds: float,
    *,
    stop_flag: threading.Event | None = None,
    allow_unverified_privacy_capture: bool | None = None,
    hud: ScreenOverlayHUD | None = None,
    config_path: Path | None = None,
) -> dict:
    if not params.get("capture_after", True):
        return result
    if settle_seconds > 0:
        sleep_interruptible(settle_seconds, stop_flag)
    else:
        check_stop_flag(stop_flag)
    try:
        shot = _capture_som_screenshot(
            adapter,
            {
                "max_width": int(params.get("max_width") or 1024),
                "max_height": int(params.get("max_height") or 640),
                "quality": int(params.get("quality") or 65),
                "som": params.get("som", True),
            },
            allow_unverified_privacy_capture=allow_unverified_privacy_capture,
            hud=hud,
            config_path=config_path,
        )
    except DesktopRpcError as err:
        if err.code in {"privacy_mask_failed", "privacy_guard_unavailable"}:
            logger.warning("capture_after_blocked code=%s", err.code)
        else:
            logger.debug("capture_after_skipped code=%s", err.code)
        return result
    except Exception as err:
        logger.debug("capture_after_skipped err=%s", type(err).__name__)
        return result
    if isinstance(shot, dict) and shot:
        out = dict(result)
        out["after_screenshot"] = shot
        return out
    return result


_TITLE_NOISE_RE = re.compile(r"(?:^\s*[\(\[【]\s*\d+\+?\s*[\)\]】]\s*|\s*[\(\[【]\s*\d+\+?\s*[\)\]】]\s*$|\s*[•·*●]\s*$)")


def _norm_win_app(win: dict | None) -> str:
    if not isinstance(win, dict):
        return ""
    raw = str(win.get("app") or win.get("process") or "").strip().lower()
    if raw.endswith(".exe"):
        raw = raw[:-4]
    return raw


def _norm_win_title(win: dict | None) -> str:
    if not isinstance(win, dict):
        return ""
    title = str(win.get("title") or "").strip()
    return _TITLE_NOISE_RE.sub("", title).strip().lower()


def _window_drifted(expected: dict | None, current: dict | None) -> tuple[bool, str, str]:
    """Return (drifted, expected_desc, current_desc) when foreground window switched or became unreadable."""
    if not isinstance(expected, dict):
        return (False, "", "")
    exp_app = _norm_win_app(expected)
    exp_title = _norm_win_title(expected)
    if not exp_app and not exp_title:
        return (False, "", "")
    exp_desc = str(expected.get("app") or expected.get("process") or expected.get("title") or "原窗口")
    if not isinstance(current, dict):
        return (True, exp_desc, "无法读取当前窗口")
    cur_app = _norm_win_app(current)
    cur_title = _norm_win_title(current)
    if not cur_app and not cur_title:
        return (True, exp_desc, "无法读取当前窗口")
    cur_desc = str(current.get("app") or current.get("process") or current.get("title") or "未知窗口")
    if exp_app and cur_app and exp_app != cur_app:
        return (True, exp_desc, cur_desc)
    if exp_app and not cur_app:
        return (True, exp_desc, cur_desc)
    if exp_title and cur_title and exp_title != cur_title:
        # Allow minor suffix/prefix shifts within the same document/page; flag completely different titles.
        if exp_title not in cur_title and cur_title not in exp_title:
            return (
                True,
                f"{exp_desc} - {expected.get('title', '')[:40]}",
                f"{cur_desc} - {current.get('title', '')[:40]}",
            )
    return (False, exp_desc, cur_desc)


def _point_in_confirm_bubble(
    x: int | float | None,
    y: int | float | None,
    rect: tuple[int, int, int, int] | None,
    *,
    margin: int = _SELF_APPROVAL_SAFETY_MARGIN,
) -> bool:
    if x is None or y is None or rect is None or len(rect) != 4:
        return False
    x0, y0, x1, y1 = rect
    px = float(x)
    py = float(y)
    return (x0 - margin) <= px <= (x1 + margin) and (y0 - margin) <= py <= (y1 + margin)


def _rect_from_element(elem: dict[str, Any] | None) -> tuple[float, float, float, float] | None:
    if not isinstance(elem, dict):
        return None
    try:
        cx = float(elem["x"])
        cy = float(elem["y"])
        w = float(elem["width"])
        h = float(elem["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)


def _rect_contains_point(
    rect: tuple[float, float, float, float],
    point: tuple[float, float],
    *,
    tol: float = _FOCUS_GEOMETRY_TOLERANCE,
) -> bool:
    x0, y0, x1, y1 = rect
    px, py = point
    return (x0 - tol) <= px <= (x1 + tol) and (y0 - tol) <= py <= (y1 + tol)


def _rects_overlap(
    r1: tuple[float, float, float, float],
    r2: tuple[float, float, float, float],
    *,
    tol: float = _FOCUS_GEOMETRY_TOLERANCE,
) -> bool:
    return not (
        r1[2] + tol < r2[0]
        or r2[2] + tol < r1[0]
        or r1[3] + tol < r2[1]
        or r2[3] + tol < r1[1]
    )


def _extract_expected_target(params: dict[str, Any]) -> dict[str, Any]:
    """Normalize target control hints (`element_name`, `element_role`, `target_rect`, click point)."""
    nested = params.get("expected_target") or params.get("target_element")
    nested_dict = nested if isinstance(nested, dict) else {}
    name = str(params.get("element_name") or nested_dict.get("name") or "").strip()
    role = str(params.get("element_role") or nested_dict.get("role") or "").strip()
    raw_rect = params.get("target_rect") or nested_dict.get("target_rect")
    rect: tuple[float, float, float, float] | None = None
    if isinstance(raw_rect, dict):
        rect = _rect_from_element(raw_rect)
    elif isinstance(raw_rect, (list, tuple)) and len(raw_rect) == 4:
        try:
            rect = (float(raw_rect[0]), float(raw_rect[1]), float(raw_rect[2]), float(raw_rect[3]))
        except (TypeError, ValueError):
            rect = None
    elif nested_dict:
        rect = _rect_from_element(nested_dict)
    click_point: tuple[float, float] | None = None
    if params.get("x") is not None and params.get("y") is not None:
        try:
            click_point = (float(params["x"]), float(params["y"]))
        except (TypeError, ValueError):
            click_point = None
    if click_point is None and rect is None:
        point_src = raw_rect if isinstance(raw_rect, dict) else nested_dict
        if isinstance(point_src, dict) and point_src.get("x") is not None and point_src.get("y") is not None:
            try:
                click_point = (float(point_src["x"]), float(point_src["y"]))
            except (TypeError, ValueError):
                click_point = None
    return {
        "name": name,
        "role": role,
        "rect": rect,
        "click_point": click_point,
    }


def _focused_matches_target(focused: dict[str, Any], target: dict[str, Any]) -> tuple[bool, str]:
    """Verify locally (~10ms) that the focused AX/UIA element belongs to the expected target."""
    cur_name = str(focused.get("name") or "").strip()
    cur_role = str(focused.get("role") or "").strip()
    cur_rect = _rect_from_element(focused)

    exp_name = str(target.get("name") or "").strip()
    exp_role = str(target.get("role") or "").strip()
    exp_rect = target.get("rect")
    click_pt = target.get("click_point")

    if exp_name:
        if not cur_name or cur_name.casefold() != exp_name.casefold():
            return (False, f"焦点名称变化（预期 {exp_name!r}，实际 {cur_name!r}）")
    if exp_role:
        if not cur_role or cur_role.casefold() != exp_role.casefold():
            return (False, f"焦点控件类型变化（预期 {exp_role!r}，实际 {cur_role!r}）")

    # When name is absent, two unnamed inputs can share the same role; require geometry match too.
    if not exp_name:
        if cur_rect is None:
            return (False, "当前焦点缺少控件名称与几何范围，无法确认仍位于原目标控件")
        if isinstance(click_pt, tuple):
            if not _rect_contains_point(cur_rect, click_pt):
                return (False, "当前焦点几何范围未包含目标点击点")
        elif isinstance(exp_rect, tuple):
            if not _rects_overlap(cur_rect, exp_rect):
                return (False, "当前焦点几何范围已偏离原目标控件")
        else:
            return (False, "缺少目标控件标识，无法确认焦点未漂移")
    elif cur_rect is not None and isinstance(exp_rect, tuple):
        # Even if name matched (e.g. duplicate labels), verify geometry didn't teleport away.
        if not _rects_overlap(cur_rect, exp_rect, tol=24.0):
            return (False, "当前焦点位置已偏离原目标控件区域")
    elif cur_rect is not None and isinstance(click_pt, tuple):
        if not _rect_contains_point(cur_rect, click_pt, tol=24.0):
            return (False, "当前焦点位置未覆盖原目标点击点")

    return (True, "")


def _build_micro_combo_verifier(
    adapter: DesktopAdapter,
    params: dict[str, Any],
    *,
    gui_action: str,
    stop_flag: threading.Event | None = None,
):
    """Build local ~10ms AX/UIA re-verification hook for micro-combos (`click_and_type` / `submit=True`)."""
    expected_window = params.get("expected_window")
    if isinstance(expected_window, dict) and (expected_window.get("app") or expected_window.get("process") or expected_window.get("title")):
        baseline_window: dict | None = dict(expected_window)
    else:
        try:
            cur = adapter.active_window()
            baseline_window = (
                dict(cur)
                if isinstance(cur, dict) and (cur.get("app") or cur.get("process") or cur.get("title"))
                else None
            )
        except Exception:
            baseline_window = None

    locked_target = _extract_expected_target(params)

    # For standalone `paste_text`/`type_text` with `submit=True` (no click step), lock baseline focus beforehand
    # when the caller did not supply explicit target metadata or click point.
    pre_focus_captured = False
    pre_focus_obj: dict[str, Any] | None = None
    if gui_action in {"paste_text", "type_text"} and not (
        locked_target["name"]
        or locked_target["role"]
        or locked_target["rect"]
        or locked_target["click_point"]
    ):
        pre_focus_captured = True
        try:
            raw_pre = adapter.focused_element_fast()
        except Exception:
            raw_pre = None
        if isinstance(raw_pre, dict) and raw_pre:
            pre_focus_obj = raw_pre
            locked_target["name"] = str(raw_pre.get("name") or "").strip()
            locked_target["role"] = str(raw_pre.get("role") or "").strip()
            locked_target["rect"] = _rect_from_element(raw_pre)

    def _verify(stage: str) -> None:
        check_stop_flag(stop_flag)
        if stage == "before_input":
            stage_label = "输入前"
        elif stage == "after_click":
            stage_label = "点击后"
        else:
            stage_label = "回车前"
        has_partial = bool(
            (gui_action == "click_and_type")
            or (stage == "before_return" and gui_action in {"paste_text", "type_text"})
        )
        partial_steps = 2 if (gui_action == "click_and_type" and stage == "before_return") else (1 if has_partial else 0)

        if baseline_window is None:
            raise DesktopRpcError(
                "screen_changed",
                f"{stage_label}无法确认原前景窗口上下文，已立即中止剩余微连招步骤以防误输入或误发送。",
                partial_side_effect=has_partial,
                completed_steps=partial_steps,
                detail={"stage": stage, "reason": "missing_baseline_window"},
            )

        if stage == "before_input":
            if pre_focus_captured:
                if not isinstance(pre_focus_obj, dict) or not pre_focus_obj:
                    raise DesktopRpcError(
                        "screen_changed",
                        "输入前无法读取当前焦点控件，已立即中止输入与回车以防误发送。",
                        partial_side_effect=False,
                        completed_steps=0,
                        detail={"stage": stage, "reason": "focus_unreadable"},
                    )
                if pre_focus_obj.get("is_password"):
                    raise DesktopRpcError(
                        "screen_changed",
                        "输入前检测到焦点落入密码输入框，已立即中止自动输入与回车。",
                        partial_side_effect=False,
                        completed_steps=0,
                        detail={"stage": stage, "reason": "password_field_focused"},
                    )
                if not locked_target["name"] and locked_target["rect"] is None:
                    raise DesktopRpcError(
                        "screen_changed",
                        "输入前当前焦点缺少控件名称与几何范围，已立即中止输入与回车。",
                        partial_side_effect=False,
                        completed_steps=0,
                        detail={"stage": stage, "reason": "missing_target_anchor"},
                    )
                return

        if stage == "before_return" and not (
            locked_target["name"]
            or locked_target["role"]
            or locked_target["rect"]
            or locked_target["click_point"]
        ):
            raise DesktopRpcError(
                "screen_changed",
                "回车前缺少有效的原目标控件锚点，已拒绝盲发回车。",
                partial_side_effect=has_partial,
                completed_steps=partial_steps,
                detail={"stage": stage, "reason": "missing_target_anchor"},
            )

        try:
            current_window = adapter.active_window()
        except Exception:
            current_window = None
        drifted, exp_desc, cur_desc = _window_drifted(baseline_window, current_window)
        if drifted:
            raise DesktopRpcError(
                "screen_changed",
                f"{stage_label}检测到前景窗口已变化（原：{exp_desc} → 现：{cur_desc}），已立即中止剩余微连招步骤。",
                partial_side_effect=has_partial,
                completed_steps=partial_steps,
                detail={"stage": stage, "reason": "window_drifted"},
            )

        try:
            focused = adapter.focused_element_fast()
        except Exception:
            focused = None
        if not isinstance(focused, dict) or not focused:
            raise DesktopRpcError(
                "screen_changed",
                f"{stage_label}无法读取当前焦点控件，已立即中止剩余微连招步骤以防误输入或误发送。",
                partial_side_effect=has_partial,
                completed_steps=partial_steps,
                detail={"stage": stage, "reason": "focus_unreadable"},
            )
        if focused.get("is_password"):
            raise DesktopRpcError(
                "screen_changed",
                f"{stage_label}检测到焦点落入密码输入框，已立即中止剩余微连招步骤。",
                partial_side_effect=has_partial,
                completed_steps=partial_steps,
                detail={"stage": stage, "reason": "password_field_focused"},
            )

        matched, reason = _focused_matches_target(focused, locked_target)
        if not matched:
            raise DesktopRpcError(
                "screen_changed",
                f"{stage_label}焦点校验未通过（{reason}），已立即中止剩余微连招步骤。",
                partial_side_effect=has_partial,
                completed_steps=partial_steps,
                detail={"stage": stage, "reason": reason},
            )

        # After click verification succeeds, tighten locked target with observed focus so `before_return`
        # catches any jump to another input during paste/type.
        if stage == "after_click":
            obs_name = str(focused.get("name") or "").strip()
            obs_role = str(focused.get("role") or "").strip()
            obs_rect = _rect_from_element(focused)
            if obs_name:
                locked_target["name"] = obs_name
            if obs_role:
                locked_target["role"] = obs_role
            if obs_rect is not None:
                locked_target["rect"] = obs_rect

    return _verify


class ExecutionGuard:
    """Thread-safe emergency stop flag, monotonic exec_epoch, and strict thread exclusion lock."""

    def __init__(self, *, paused: bool = False, allow_shell: bool = False) -> None:
        self.stop_flag = threading.Event()
        self.exec_thread_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._exec_epoch: int = 0
        self._paused: bool = bool(paused)
        self._allow_shell: bool = bool(allow_shell)
        self._auto_clear_stop_for_epoch: int | None = None
        if self._paused:
            self.stop_flag.set()

    @property
    def exec_epoch(self) -> int:
        with self._state_lock:
            return self._exec_epoch

    @property
    def paused(self) -> bool:
        with self._state_lock:
            return self._paused

    @property
    def allow_shell(self) -> bool:
        with self._state_lock:
            return self._allow_shell

    def sync_epoch(self, server_epoch: int) -> int:
        """Advance local exec_epoch to match server's welcome epoch without tripping stop_flag."""
        with self._state_lock:
            target = int(server_epoch)
            if target > self._exec_epoch:
                was_auto_clear = self._auto_clear_stop_for_epoch == self._exec_epoch
                self._exec_epoch = target
                if was_auto_clear and not self._paused:
                    self._auto_clear_stop_for_epoch = target
            return self._exec_epoch

    def trigger_stop(self, *, pause: bool | None = None, min_epoch: int | None = None) -> int:
        """Synchronously assert stop_flag and bump exec_epoch to abort active & queued RPCs."""
        with self._state_lock:
            self.stop_flag.set()
            next_epoch = self._exec_epoch + 1
            if min_epoch is not None and int(min_epoch) > next_epoch:
                next_epoch = int(min_epoch)
            self._exec_epoch = next_epoch
            if pause is not None:
                self._paused = bool(pause)
            if self._paused:
                self._auto_clear_stop_for_epoch = None
            else:
                self._auto_clear_stop_for_epoch = next_epoch
            return self._exec_epoch

    def set_paused(self, paused: bool, *, min_epoch: int | None = None) -> int:
        with self._state_lock:
            is_paused = bool(paused)
            self._paused = is_paused
            if is_paused:
                self.stop_flag.set()
                next_epoch = self._exec_epoch + 1
                if min_epoch is not None and int(min_epoch) > next_epoch:
                    next_epoch = int(min_epoch)
                self._exec_epoch = next_epoch
                self._auto_clear_stop_for_epoch = None
            else:
                if min_epoch is not None and int(min_epoch) > self._exec_epoch:
                    self._exec_epoch = int(min_epoch)
                # NEVER clear stop_flag while an old execution thread may still be winding down!
                # Arm `_auto_clear_stop_for_epoch` so the next task holding `exec_thread_lock` clears it safely.
                self._auto_clear_stop_for_epoch = self._exec_epoch if self.stop_flag.is_set() else None
            return self._exec_epoch

    def set_allow_shell(self, enabled: bool) -> int:
        with self._state_lock:
            prev = self._allow_shell
            self._allow_shell = bool(enabled)
            if prev and not self._allow_shell:
                self.stop_flag.set()
                self._exec_epoch += 1
                self._auto_clear_stop_for_epoch = None if self._paused else self._exec_epoch
            return self._exec_epoch

    def validate_incoming(self, server_epoch: int | None = None, *, action: str = "") -> int:
        """Fast pre-queue check on WS receive; returns the captured local epoch."""
        with self._state_lock:
            if self._paused:
                raise DesktopRpcError("desktop_paused", "电脑操控已暂停，请点击继续后再试。")
            if action == "run_command" and not self._allow_shell:
                raise DesktopRpcError("shell_disabled", "该桌面节点未开启终端命令权限，禁止执行终端命令。")
            if server_epoch is not None and int(server_epoch) != self._exec_epoch:
                raise DesktopRpcError("desktop_aborted", "操作已因急停或暂停失效，已取消执行。")
            if self.stop_flag.is_set() and self._auto_clear_stop_for_epoch != self._exec_epoch:
                raise DesktopRpcError("desktop_aborted", "操作已中止。")
            return self._exec_epoch

    def execute_exclusive(
        self,
        expected_epoch: int | None,
        *,
        action: str,
        fn,
    ):
        """Acquire exec_thread_lock until old thread exits, re-verify epoch/stop, then run `fn`."""
        with self.exec_thread_lock:
            with self._state_lock:
                if self._paused:
                    raise DesktopRpcError("desktop_paused", "电脑操控已暂停，请点击继续后再试。")
                if action == "run_command" and not self._allow_shell:
                    raise DesktopRpcError("shell_disabled", "该桌面节点未开启终端命令权限，禁止执行终端命令。")
                if expected_epoch is not None and int(expected_epoch) != self._exec_epoch:
                    raise DesktopRpcError("desktop_aborted", "排队中的操作已因急停或暂停失效，已取消执行。")
                if self.stop_flag.is_set():
                    if self._auto_clear_stop_for_epoch == self._exec_epoch:
                        # Old execution thread has exited (we hold exec_thread_lock); safe to arm fresh epoch.
                        self.stop_flag.clear()
                        self._auto_clear_stop_for_epoch = None
                    else:
                        raise DesktopRpcError("desktop_aborted", "操作已中止。")
            return fn()


def execute_rpc(
    adapter: DesktopAdapter,
    action: str,
    params: dict,
    *,
    allow_shell: bool = False,
    allow_gui: bool = True,
    stop_flag: threading.Event | None = None,
    hud: ScreenOverlayHUD | None = None,
    confirm_bubble_rect: tuple[int, int, int, int] | None = None,
    allow_unverified_privacy_capture: bool | None = None,
    config_path: Path | None = None,
) -> dict:
    check_stop_flag(stop_flag)
    if action == "screenshot":
        return _capture_som_screenshot(
            adapter,
            params,
            allow_unverified_privacy_capture=allow_unverified_privacy_capture,
            hud=hud,
            config_path=config_path,
        )
    if action == "clipboard_get":
        return adapter.clipboard_get()
    if action == "clipboard_set":
        return adapter.clipboard_set(str(params.get("text") or ""))
    if action == "list_dir":
        return adapter.list_dir(str(params.get("path") or "~"), max_entries=int(params.get("max_entries") or 60))
    if action == "read_file":
        return adapter.read_file(
            str(params.get("path") or ""),
            offset=int(params.get("offset") or 0),
            limit=int(params.get("limit") or 6000),
        )
    if action == "open":
        res = adapter.open_target(str(params.get("target") or ""), kind=str(params.get("kind") or "auto"))
        return _attach_after_screenshot(
            adapter,
            res,
            params,
            1.0,
            stop_flag=stop_flag,
            allow_unverified_privacy_capture=allow_unverified_privacy_capture,
            hud=hud,
            config_path=config_path,
        )
    if action == "gui_action":
        if not allow_gui:
            raise DesktopRpcError("gui_disabled", "该桌面节点已启动 --no-gui，禁止鼠标与键盘自动化。")
        gui_action = str(params.get("action") or "")

        # Self-approval click protection (Task 1.1): block clicks landing in our own confirmation bubble.
        if gui_action in _CLICK_ACTIONS:
            active_rect = confirm_bubble_rect
            if active_rect is None and hud is not None:
                active_rect = hud.confirmation_bubble_rect()
            if _point_in_confirm_bubble(params.get("x"), params.get("y"), active_rect):
                raise DesktopRpcError(
                    "self_approval_blocked",
                    "检测到点击坐标落入小圆本机确认气泡区域，已拦截自动点击审批。",
                )

        expected_window = params.get("expected_window")
        if isinstance(expected_window, dict) and gui_action not in {"focus_window", "wait"}:
            try:
                current_window = adapter.active_window()
            except Exception:
                current_window = None
            drifted, exp_desc, cur_desc = _window_drifted(expected_window, current_window)
            if drifted:
                raise DesktopRpcError(
                    "screen_changed",
                    f"执行前检测到前景窗口已变化（原：{exp_desc} → 现：{cur_desc}），已取消本次操作防止误点。"
                    "请先调用 desktop_inspect_screen 重新观察当前画面。",
                )

        capture_after = bool(params.get("capture_after", True))
        submit = bool(params.get("submit"))
        gui_kwargs: dict[str, Any] = {
            "x": params.get("x"),
            "y": params.get("y"),
            "text": params.get("text"),
            "keys": params.get("keys"),
            "scroll_y": int(params.get("scroll_y") or 0),
            "submit": submit,
        }
        if gui_action == "wait":
            gui_kwargs["wait_seconds"] = params.get("wait_seconds", 1.5)

        try:
            sig_params = inspect.signature(adapter.gui_action).parameters
        except (TypeError, ValueError):
            sig_params = {}

        skipped_readback = False
        if capture_after and gui_action not in {"focus_window", "wait"} and "_readback" in sig_params:
            gui_kwargs["_readback"] = False
            skipped_readback = True

        if "stop_flag" in sig_params:
            gui_kwargs["stop_flag"] = stop_flag

        has_carried_target = any(
            params.get(k) for k in ("element_name", "element_role", "target_rect", "expected_target", "target_element")
        )
        require_target_verify = bool(params.get("require_target_verify"))
        raw_keys = params.get("keys")
        is_return_hotkey = (
            gui_action == "hotkey"
            and isinstance(raw_keys, list)
            and len(raw_keys) == 1
            and str(raw_keys[0]).strip().lower() in {"return", "enter"}
        )
        needs_pre_paste_verify = gui_action in {"paste_text", "type_text"} and has_carried_target
        needs_pre_submit_input_verify = gui_action in {"paste_text", "type_text"} and submit and not has_carried_target
        needs_pre_return_hotkey_verify = is_return_hotkey and (has_carried_target or require_target_verify)
        needs_inline_verify = gui_action == "click_and_type" or (
            gui_action in {"paste_text", "type_text"} and submit
        )
        if (
            needs_pre_paste_verify
            or needs_pre_submit_input_verify
            or needs_pre_return_hotkey_verify
            or needs_inline_verify
        ):
            verifier = _build_micro_combo_verifier(
                adapter,
                params,
                gui_action=gui_action,
                stop_flag=stop_flag,
            )
            if needs_pre_paste_verify:
                verifier("after_click")
            elif needs_pre_submit_input_verify:
                verifier("before_input")
            elif needs_pre_return_hotkey_verify:
                verifier("before_return")
            if needs_inline_verify and "verify_target" in sig_params:
                gui_kwargs["verify_target"] = verifier

        res = adapter.gui_action(gui_action, **gui_kwargs)
        settle = 0.0 if gui_action == "wait" else 0.45
        out = _attach_after_screenshot(
            adapter,
            res,
            params,
            settle,
            stop_flag=stop_flag,
            allow_unverified_privacy_capture=allow_unverified_privacy_capture,
            hud=hud,
            config_path=config_path,
        )
        if skipped_readback and "after_screenshot" not in out:
            try:
                out = {**out, **adapter.post_action_readback()}
            except Exception:
                pass
        return out
    if action == "run_command":
        if not allow_shell:
            raise DesktopRpcError("shell_disabled", "该桌面节点未开启终端命令权限，禁止执行终端命令。")
        run_kwargs: dict[str, Any] = {
            "cwd": params.get("cwd"),
            "timeout_seconds": int(params.get("timeout_seconds") or 10),
        }
        try:
            if "stop_flag" in inspect.signature(adapter.run_command).parameters:
                run_kwargs["stop_flag"] = stop_flag
        except (TypeError, ValueError):
            pass
        return adapter.run_command(str(params.get("command") or ""), **run_kwargs)
    raise DesktopRpcError("unsupported_action", f"未知操作：{action}")


def _describe_rpc_for_hud(action: str, params: dict) -> tuple[str, str]:
    if action == "screenshot":
        return ("正在查看屏幕", "")
    if action == "open":
        return ("正在打开", "")
    if action == "gui_action":
        sub = str(params.get("action") or "").strip()
        if sub in {"click", "double_click", "right_click", "move"}:
            return ("正在点击", "")
        if sub in {"type_text", "paste_text", "click_and_type"}:
            return ("正在输入", "")
        if sub == "hotkey":
            return ("正在操作", "")
        if sub == "scroll":
            return ("正在滚动", "")
        return ("正在操作", "")
    if action in {"clipboard_get", "clipboard_set"}:
        return ("正在操作", "")
    if action in {"list_dir", "read_file"}:
        return ("正在查看文件", "")
    if action == "run_command":
        return ("正在执行", "")
    return ("正在操作", "")


async def _handle_request(
    ws,
    adapter: DesktopAdapter,
    msg: dict,
    *,
    allow_shell: bool,
    allow_gui: bool,
    hud: ScreenOverlayHUD | None = None,
    rpc_lock: asyncio.Lock | None = None,
    guard: ExecutionGuard | None = None,
    expected_epoch: int | None = None,
    allow_unverified_privacy_capture: bool | None = None,
    config_path: Path | None = None,
) -> None:
    req_id = msg.get("request_id")
    action = str(msg.get("action") or "")
    raw_params = msg.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
    label, detail = _describe_rpc_for_hud(action, params)
    logger.info("[RPC] %s %s", action, detail or "-")

    def _run_sync() -> dict:
        active_guard = guard
        effective_allow_shell = active_guard.allow_shell if active_guard is not None else allow_shell
        stop_flag = active_guard.stop_flag if active_guard is not None else None
        if active_guard is not None:
            return active_guard.execute_exclusive(
                expected_epoch,
                action=action,
                fn=lambda: execute_rpc(
                    adapter,
                    action,
                    params,
                    allow_shell=active_guard.allow_shell,
                    allow_gui=allow_gui,
                    stop_flag=stop_flag,
                    hud=hud,
                    allow_unverified_privacy_capture=allow_unverified_privacy_capture,
                    config_path=config_path,
                ),
            )
        return execute_rpc(
            adapter,
            action,
            params,
            allow_shell=effective_allow_shell,
            allow_gui=allow_gui,
            stop_flag=stop_flag,
            hud=hud,
            allow_unverified_privacy_capture=allow_unverified_privacy_capture,
            config_path=config_path,
        )

    async def _run() -> None:
        if hud is not None and not (guard is not None and guard.paused):
            hud.show(label, detail)
        started = time.perf_counter()
        try:
            result = await asyncio.to_thread(_run_sync)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.info("[RPC] %s -> ok (%dms)", action, elapsed_ms)
            await ws.send(json.dumps({"type": "rpc_response", "request_id": req_id, "ok": True, "result": result}, ensure_ascii=False))
        except DesktopRpcError as error:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("[RPC] %s -> error:%s (%dms): %s", action, error.code, elapsed_ms, error.message)
            err_payload: dict[str, Any] = {"code": error.code, "message": error.message}
            if getattr(error, "partial_side_effect", False):
                err_payload["partial_side_effect"] = True
                err_payload["completed_steps"] = int(getattr(error, "completed_steps", 0) or 0)
            if getattr(error, "detail", None):
                err_payload["detail"] = error.detail
            await ws.send(json.dumps({
                "type": "rpc_response",
                "request_id": req_id,
                "ok": False,
                "error": err_payload,
            }, ensure_ascii=False))
        except Exception as error:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("[RPC] %s -> exception:%s (%dms)", action, type(error).__name__, elapsed_ms)
            await ws.send(json.dumps({
                "type": "rpc_response",
                "request_id": req_id,
                "ok": False,
                "error": {"code": "desktop_internal_error", "message": f"本地执行异常：{type(error).__name__}"},
            }, ensure_ascii=False))
        finally:
            if hud is not None and not (guard is not None and guard.paused):
                hud.schedule_hide(4.5)

    if rpc_lock is not None:
        async with rpc_lock:
            await _run()
    else:
        await _run()


async def _heartbeat_loop(ws) -> None:
    while True:
        await asyncio.sleep(30.0)
        await ws.send(json.dumps({"type": "ping"}))


class DesktopNodeController:
    """Thread-safe lifecycle and mode controller for embedding run_node inside the tray companion."""

    def __init__(self, initial_mode: str = "auto", on_state_change=None, *, allow_shell: bool = False):
        self.mode: str = initial_mode if initial_mode in {"off", "confirm", "auto"} else "auto"
        self.connected: bool = False
        self.paused: bool = False
        self.allow_shell: bool = bool(allow_shell)
        self.exec_epoch: int = 0
        self.degraded_notice: str = ""
        self.last_error: str = ""
        self.on_state_change = on_state_change
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._cmd_queue: asyncio.Queue[dict] | None = None
        self._guard: ExecutionGuard | None = None
        self._hud: Any | None = None
        self._hud_suppressed: bool = False

    def bind_hud(self, hud: Any | None) -> None:
        self._hud = hud
        if hud is not None and hasattr(hud, "set_suppressed"):
            hud.set_suppressed(self._hud_suppressed)

    def set_hud_suppressed(self, suppressed: bool) -> None:
        self._hud_suppressed = bool(suppressed)
        hud = self._hud
        if hud is not None and hasattr(hud, "set_suppressed"):
            hud.set_suppressed(self._hud_suppressed)

    def bind(self, loop: asyncio.AbstractEventLoop, *, guard: ExecutionGuard | None = None) -> None:
        self._loop = loop
        self._stop_event = asyncio.Event()
        self._cmd_queue = asyncio.Queue()
        if guard is not None:
            self._guard = guard

    def snapshot(self) -> dict:
        return {
            "connected": self.connected,
            "mode": self.mode,
            "paused": self.paused,
            "allow_shell": self.allow_shell,
            "exec_epoch": self.exec_epoch,
            "degraded_notice": self.degraded_notice,
            "last_error": self.last_error,
        }

    def notify(
        self,
        *,
        connected: bool | None = None,
        mode: str | None = None,
        paused: bool | None = None,
        allow_shell: bool | None = None,
        exec_epoch: int | None = None,
        degraded_notice: str | None = None,
        last_error: str | None = None,
    ) -> None:
        if connected is not None:
            self.connected = connected
        if mode is not None and mode in {"off", "confirm", "auto"}:
            self.mode = mode
        if paused is not None:
            self.paused = bool(paused)
        if allow_shell is not None:
            self.allow_shell = bool(allow_shell)
        if exec_epoch is not None:
            self.exec_epoch = int(exec_epoch)
        if degraded_notice is not None:
            self.degraded_notice = degraded_notice
        if last_error is not None:
            self.last_error = last_error
        if callable(self.on_state_change):
            try:
                self.on_state_change(self.snapshot())
            except Exception:
                pass

    def request_pause(self, paused: bool) -> None:
        is_paused = bool(paused)
        self.paused = is_paused
        if self._guard is not None:
            self.exec_epoch = self._guard.set_paused(is_paused)
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._cmd_queue.put_nowait, {"type": "set_pause", "paused": is_paused})
        else:
            self.notify(paused=is_paused, exec_epoch=self.exec_epoch)

    def request_emergency_stop(self, *, reason: str = "double_esc") -> None:
        """Immediately assert stop_flag + bump exec_epoch + pause from any thread (e.g. Esc watcher)."""
        self.paused = True
        if self._guard is not None:
            self.exec_epoch = self._guard.trigger_stop(pause=True)
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(
                self._cmd_queue.put_nowait,
                {"type": "emergency_stop", "reason": reason},
            )
        else:
            self.notify(paused=True, exec_epoch=self.exec_epoch)

    def request_allow_shell(self, enabled: bool) -> None:
        allow = bool(enabled)
        self.allow_shell = allow
        if self._guard is not None:
            self.exec_epoch = self._guard.set_allow_shell(allow)
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(
                self._cmd_queue.put_nowait,
                {"type": "set_allow_shell", "allow_shell": allow},
            )
        else:
            self.notify(allow_shell=allow, exec_epoch=self.exec_epoch)

    def request_mode(self, mode: str) -> None:
        if mode not in {"off", "confirm", "auto"}:
            return
        self.mode = mode
        if mode == "off" and self._guard is not None:
            self.exec_epoch = self._guard.trigger_stop(pause=False)
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._cmd_queue.put_nowait, {"type": "set_mode", "mode": mode})
        else:
            self.notify(mode=mode, exec_epoch=self.exec_epoch)

    def request_abort(self) -> None:
        if self._guard is not None:
            self.exec_epoch = self._guard.trigger_stop(pause=False)
        self.paused = False
        self.request_mode("off")

    def request_approval(self, approval_id: str, decision: str) -> None:
        clean_id = (approval_id or "").strip()
        clean_dec = (decision or "").strip().lower()
        if not clean_id or clean_dec not in {"approve", "deny", "approve_desktop_lease"}:
            return
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(
                self._cmd_queue.put_nowait,
                {"type": "approval_decision", "approval_id": clean_id, "decision": clean_dec},
            )

    def stop(self) -> None:
        if self._guard is not None:
            self._guard.trigger_stop()
        if self._loop is not None and self._stop_event is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._cmd_queue.put_nowait, {"type": "stop"})


async def _idle_watchdog(
    ws,
    state: dict,
    guard: ExecutionGuard,
    hud: ScreenOverlayHUD | None,
    idle_timeout: float,
    controller: DesktopNodeController | None = None,
) -> None:
    if idle_timeout <= 0:
        return
    while True:
        await asyncio.sleep(15.0)
        if state.get("mode") != "confirm":
            continue
        ref = max(float(state.get("last_rpc_at") or 0.0), float(state.get("confirm_since") or 0.0))
        if ref > 0 and (time.monotonic() - ref) >= idle_timeout:
            state["mode"] = "off"
            epoch = guard.trigger_stop(pause=False)
            state["paused"] = False
            if hud is not None:
                hud.hide()
            if controller is not None:
                controller.notify(mode="off", paused=False, exec_epoch=epoch)
            logger.info("Confirm mode idle for %.0fs; auto-switched to off", idle_timeout)
            try:
                await ws.send(json.dumps({
                    "type": "mode_state",
                    "control_mode": "off",
                    "paused": False,
                    "exec_epoch": epoch,
                    "reason": "idle_timeout",
                }))
            except Exception:
                return


async def _controller_loop(
    ws,
    state: dict,
    guard: ExecutionGuard,
    adapter: DesktopAdapter,
    resolved_id: str,
    allow_gui: bool,
    hud: ScreenOverlayHUD | None,
    controller: DesktopNodeController,
) -> None:
    if controller._cmd_queue is None:
        return
    while True:
        cmd = await controller._cmd_queue.get()
        kind = cmd.get("type")
        if kind == "stop":
            await ws.close()
            return
        if kind == "set_pause":
            is_paused = bool(cmd.get("paused"))
            epoch = guard.exec_epoch if guard.paused == is_paused else guard.set_paused(is_paused)
            state["paused"] = is_paused
            if hud is not None:
                if is_paused:
                    hud.show("已暂停操控", "可人工接管，完成后点击继续", tone="paused")
                else:
                    hud.hide()
            controller.notify(paused=is_paused, exec_epoch=epoch)
            try:
                await ws.send(json.dumps({
                    "type": "mode_state",
                    "control_mode": state.get("mode") or "auto",
                    "paused": is_paused,
                    "exec_epoch": epoch,
                }))
            except Exception:
                return
        if kind == "emergency_stop":
            reason = str(cmd.get("reason") or "double_esc")
            epoch = guard.exec_epoch
            state["paused"] = True
            if hud is not None:
                hud.show("已急停并暂停操控", "双击 Esc 已生效，点击图标或托盘可恢复", tone="paused")
            controller.notify(paused=True, exec_epoch=epoch)
            try:
                await ws.send(json.dumps({
                    "type": "mode_state",
                    "control_mode": state.get("mode") or "auto",
                    "paused": True,
                    "exec_epoch": epoch,
                    "reason": reason,
                }))
            except Exception:
                return
        if kind == "set_allow_shell":
            allow = bool(cmd.get("allow_shell"))
            epoch = guard.exec_epoch if guard.allow_shell == allow else guard.set_allow_shell(allow)
            controller.notify(allow_shell=allow, exec_epoch=epoch)
            try:
                await ws.send(json.dumps({
                    "type": "mode_state",
                    "control_mode": state.get("mode") or "auto",
                    "paused": guard.paused,
                    "exec_epoch": epoch,
                    "capabilities": adapter.capabilities(allow_shell=guard.allow_shell, allow_gui=allow_gui),
                    "reason": "allow_shell_changed",
                }))
            except Exception:
                return
        if kind == "approval_decision":
            approval_id = str(cmd.get("approval_id") or "").strip()
            decision = str(cmd.get("decision") or "").strip().lower()
            if approval_id and decision in {"approve", "deny", "approve_desktop_lease"}:
                if hud is not None:
                    hud.mark_approval_terminal(approval_id)
                try:
                    await ws.send(json.dumps({
                        "type": "approval_decision",
                        "node_id": resolved_id,
                        "approval_id": approval_id,
                        "decision": decision,
                    }, ensure_ascii=False))
                except Exception:
                    return
        if kind == "set_mode":
            new_mode = str(cmd.get("mode") or "").strip().lower()
            if new_mode in {"off", "confirm", "auto"}:
                state["mode"] = new_mode
                epoch = guard.exec_epoch
                payload: dict[str, Any] = {
                    "type": "mode_state",
                    "control_mode": new_mode,
                    "exec_epoch": epoch,
                    "reason": "local_switch",
                }
                if new_mode == "confirm":
                    state["confirm_since"] = time.monotonic()
                elif new_mode == "off":
                    epoch = guard.trigger_stop(pause=False)
                    state["paused"] = False
                    payload["paused"] = False
                    payload["exec_epoch"] = epoch
                    if hud is not None:
                        hud.hide()
                controller.notify(mode=new_mode, paused=False if new_mode == "off" else None, exec_epoch=epoch)
                try:
                    await ws.send(json.dumps(payload))
                except Exception:
                    return


def _build_wss_ssl_context(server: str) -> ssl.SSLContext | None:
    if not str(server or "").strip().lower().startswith("wss://"):
        return None
    try:
        import certifi

        cafile = certifi.where()
        if cafile and Path(cafile).is_file():
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass
    return ssl.create_default_context()


async def run_node(
    *,
    server: str,
    token: str,
    node_id: str | None = None,
    name: str | None = None,
    allow_shell: bool = False,
    allow_gui: bool = True,
    use_system_proxy: bool = False,
    show_hud: bool = True,
    control_mode: str = "auto",
    idle_timeout_seconds: float = 600.0,
    controller: DesktopNodeController | None = None,
    lock_path: Path | None = None,
    hud_emit=None,
    allow_unverified_privacy_capture: bool | None = None,
    config_path: Path | None = None,
) -> None:
    try:
        import websockets
    except ImportError as error:
        raise RuntimeError("缺少依赖 websockets：请运行 pip install -r desktop_node/requirements-node.txt") from error

    ensure_secure_ws_url(server)
    if config_path is not None:
        register_sensitive_path(config_path)
    register_sensitive_path(_DEFAULT_CLIENT_CONFIG_PATH)

    acting_lock = acquire_acting_lock(lock_path)
    try:
        adapter = build_adapter()
    except Exception:
        release_acting_lock(acting_lock)
        raise
    check_perms = getattr(adapter, "check_permissions", None)
    if callable(check_perms):
        perms = check_perms()
        if isinstance(perms, dict):
            missing = []
            if perms.get("screen_recording") is False:
                missing.append("录屏与系统录音")
            if perms.get("accessibility") is False:
                missing.append("辅助功能")
            if missing:
                app_label = "XiaoyuanTray" if getattr(sys, "frozen", False) else "当前终端"
                logger.warning(
                    "macOS 缺少权限 [%s]！请前往 系统设置 → 隐私与安全性 授权 %s，否则无法看清应用窗口或点击输入。",
                    "、".join(missing),
                    app_label,
                )

    initial_paused = bool(controller.paused) if controller is not None else False
    initial_allow_shell = bool(controller.allow_shell) if controller is not None else bool(allow_shell)
    guard = ExecutionGuard(paused=initial_paused, allow_shell=initial_allow_shell)

    native_hud = None
    effective_hud_emit = hud_emit
    if show_hud and effective_hud_emit is None:
        try:
            from .hud_native import NativeTopBarHUD

            def _toggle_pause_from_hud() -> None:
                if controller is not None:
                    controller.request_pause(not controller.paused)
                else:
                    guard.set_paused(not guard.paused)

            def _approval_from_hud(approval_id: str, decision: str) -> None:
                if controller is not None:
                    controller.request_approval(approval_id, decision)

            native_hud = NativeTopBarHUD(
                on_toggle_pause=_toggle_pause_from_hud,
                on_approval=_approval_from_hud,
            )
            effective_hud_emit = native_hud.emit
        except Exception as err:
            logger.debug("native_topbar_hud_init_skipped err=%s", type(err).__name__)
    hud = ScreenOverlayHUD(enabled=show_hud, emit=effective_hud_emit, native_hud=native_hud)
    if controller is not None:
        controller.bind_hud(hud)

    hostname = socket.gethostname()
    resolved_id = (node_id or default_node_id(adapter.os_name, hostname)).strip()
    resolved_name = (name or f"{hostname} ({'Mac' if adapter.os_name == 'macos' else 'Windows'})").strip()
    headers = {"Authorization": f"Bearer {token}"}
    backoff = 2.0

    loop = asyncio.get_running_loop()
    if controller is not None:
        controller.bind(loop, guard=guard)

    def _on_double_esc() -> None:
        logger.warning("Local double-Esc emergency stop triggered!")
        if controller is not None:
            controller.request_emergency_stop(reason="double_esc")
        else:
            guard.trigger_stop(pause=True)
            hud.show("已急停并暂停操控", "双击 Esc 已生效", tone="paused")

    def _on_esc_degraded(reason: str) -> None:
        if controller is not None:
            controller.notify(degraded_notice=reason)

    esc_watcher = DoubleEscWatcher(on_trigger=_on_double_esc, on_degraded=_on_esc_degraded)

    initial_mode = controller.mode if controller is not None else control_mode
    mode_state: dict[str, Any] = {
        "mode": initial_mode if initial_mode in {"off", "confirm", "auto"} else "auto",
        "paused": guard.paused,
        "confirm_since": time.monotonic(),
        "last_rpc_at": 0.0,
    }
    rpc_lock = asyncio.Lock()
    in_flight_rpc_tasks: set[asyncio.Task[Any]] = set()

    def _sync_esc_watcher() -> None:
        active = bool(in_flight_rpc_tasks) and mode_state["mode"] != "off" and not guard.paused
        esc_watcher.set_active(active)

    try:
        while True:
            if controller is not None and controller._stop_event is not None and controller._stop_event.is_set():
                return
            hb_task: asyncio.Task | None = None
            idle_task: asyncio.Task | None = None
            ctrl_task: asyncio.Task | None = None

            async def _cleanup_disconnected_connection() -> None:
                nonlocal hb_task, idle_task, ctrl_task
                # Immediately invalidate queued/running RPC tasks upon WS disconnect (before any backoff sleep),
                # while preserving the user's paused state.
                if in_flight_rpc_tasks:
                    guard.trigger_stop(pause=guard.paused)
                    for pending_rpc in list(in_flight_rpc_tasks):
                        if not pending_rpc.done():
                            pending_rpc.cancel()
                    in_flight_rpc_tasks.clear()
                _sync_esc_watcher()
                if not guard.paused:
                    hud.hide()
                if controller is not None:
                    controller.notify(connected=False)
                bg_tasks = (hb_task, idle_task, ctrl_task)
                hb_task = None
                idle_task = None
                ctrl_task = None
                for bg_task in bg_tasks:
                    if bg_task is not None:
                        bg_task.cancel()
                        try:
                            await bg_task
                        except (asyncio.CancelledError, Exception):
                            pass

            try:
                logger.info("Connecting desktop node [%s / %s] -> %s", resolved_id, adapter.os_name, server)
                ssl_ctx = _build_wss_ssl_context(server)
                connect_kwargs: dict[str, Any] = {
                    "additional_headers": headers,
                    "proxy": True if use_system_proxy else None,
                    "max_size": 8 * 1024 * 1024,
                    "ping_interval": 20,
                    "ping_timeout": 20,
                }
                if ssl_ctx is not None:
                    connect_kwargs["ssl"] = ssl_ctx
                try:
                    async with websockets.connect(server, **connect_kwargs) as ws:
                        backoff = 2.0
                        # Preserve local paused state & exec_epoch across reconnects (Plan 1.4).
                        mode_state["paused"] = guard.paused
                        screen = await asyncio.to_thread(adapter.screen_size)
                        await ws.send(json.dumps({
                            "type": "hello",
                            "node_id": resolved_id,
                            "name": resolved_name,
                            "os": adapter.os_name,
                            "hostname": hostname,
                            "arch": platform.machine(),
                            "screen": screen,
                            "control_mode": mode_state["mode"],
                            "paused": guard.paused,
                            "exec_epoch": guard.exec_epoch,
                            "idle_timeout_seconds": idle_timeout_seconds,
                            "capabilities": adapter.capabilities(allow_shell=guard.allow_shell, allow_gui=allow_gui),
                        }, ensure_ascii=False))
                        _sync_esc_watcher()
                        if guard.paused:
                            hud.show("已暂停操控", "重连后保持暂停，点击图标或托盘可恢复", tone="paused")
                        hb_task = asyncio.create_task(_heartbeat_loop(ws))
                        idle_task = asyncio.create_task(
                            _idle_watchdog(ws, mode_state, guard, hud, idle_timeout_seconds, controller)
                        )
                        if controller is not None:
                            ctrl_task = asyncio.create_task(
                                _controller_loop(ws, mode_state, guard, adapter, resolved_id, allow_gui, hud, controller)
                            )
                        while True:
                            raw = await ws.recv()
                            msg = json.loads(raw)
                            if not isinstance(msg, dict):
                                continue
                            kind = msg.get("type")
                            if kind == "welcome":
                                raw_epoch = msg.get("exec_epoch")
                                if isinstance(raw_epoch, int) and not isinstance(raw_epoch, bool):
                                    guard.sync_epoch(raw_epoch)
                                logger.info(
                                    "Connected! Node ready: %s (%s, mode=%s, paused=%s, epoch=%d)",
                                    resolved_name,
                                    screen,
                                    mode_state["mode"],
                                    guard.paused,
                                    guard.exec_epoch,
                                )
                                if controller is not None:
                                    controller.notify(
                                        connected=True,
                                        mode=mode_state["mode"],
                                        paused=guard.paused,
                                        exec_epoch=guard.exec_epoch,
                                        last_error="",
                                    )
                            elif kind == "set_mode":
                                new_mode = str(msg.get("mode") or "").strip().lower()
                                if new_mode in {"off", "confirm", "auto"}:
                                    mode_state["mode"] = new_mode
                                    if new_mode == "confirm":
                                        mode_state["confirm_since"] = time.monotonic()
                                    elif new_mode == "off":
                                        epoch = guard.trigger_stop(pause=False)
                                        mode_state["paused"] = False
                                        hud.hide()
                                        if controller is not None:
                                            controller.notify(mode=new_mode, paused=False, exec_epoch=epoch)
                                    else:
                                        if controller is not None:
                                            controller.notify(mode=new_mode)
                                    _sync_esc_watcher()
                                    logger.info("Control mode switched to %s", new_mode)
                            elif kind == "pause_state":
                                is_paused = bool(msg.get("paused"))
                                raw_epoch = msg.get("exec_epoch")
                                srv_epoch = int(raw_epoch) if isinstance(raw_epoch, int) else None
                                epoch = guard.set_paused(is_paused, min_epoch=srv_epoch)
                                mode_state["paused"] = is_paused
                                _sync_esc_watcher()
                                if is_paused:
                                    hud.show("已暂停", tone="paused")
                                else:
                                    hud.hide()
                                if controller is not None:
                                    controller.notify(paused=is_paused, exec_epoch=epoch)
                                await ws.send(json.dumps({
                                    "type": "mode_state",
                                    "control_mode": mode_state["mode"],
                                    "paused": guard.paused,
                                    "exec_epoch": epoch,
                                }))
                            elif kind == "bubble":
                                hud.show_bubble(
                                    kind=str(msg.get("kind") or "reply"),
                                    text=str(msg.get("text") or ""),
                                    approval_id=str(msg.get("approval_id") or ""),
                                    ttl_ms=int(msg.get("ttl_ms") or 5500),
                                )
                            elif kind == "bubble_clear":
                                hud.clear_bubble(str(msg.get("approval_id") or ""))
                            elif kind == "abort":
                                raw_epoch = msg.get("exec_epoch")
                                srv_epoch = int(raw_epoch) if isinstance(raw_epoch, int) else None
                                epoch = guard.trigger_stop(min_epoch=srv_epoch)
                                logger.info("Received abort signal from server; stop_flag set & exec_epoch=%d", epoch)
                                if controller is not None:
                                    controller.notify(paused=guard.paused, exec_epoch=epoch)
                                if not guard.paused:
                                    hud.hide()
                                await ws.send(json.dumps({
                                    "type": "mode_state",
                                    "control_mode": mode_state["mode"],
                                    "paused": guard.paused,
                                    "exec_epoch": epoch,
                                    "reason": "abort_ack",
                                }))
                            elif kind == "rpc_request":
                                if mode_state["mode"] == "off":
                                    await ws.send(json.dumps({
                                        "type": "rpc_response",
                                        "request_id": msg.get("request_id"),
                                        "ok": False,
                                        "error": {"code": "desktop_control_off", "message": "电脑操控未开启，请先打开操控开关。"},
                                    }, ensure_ascii=False))
                                    continue
                                raw_epoch = msg.get("exec_epoch")
                                srv_epoch = int(raw_epoch) if isinstance(raw_epoch, int) else None
                                action_name = str(msg.get("action") or "")
                                try:
                                    queued_epoch = guard.validate_incoming(srv_epoch, action=action_name)
                                except DesktopRpcError as reject_err:
                                    await ws.send(json.dumps({
                                        "type": "rpc_response",
                                        "request_id": msg.get("request_id"),
                                        "ok": False,
                                        "error": {"code": reject_err.code, "message": reject_err.message},
                                    }, ensure_ascii=False))
                                    continue
                                mode_state["last_rpc_at"] = time.monotonic()
                                rpc_task = asyncio.create_task(_handle_request(
                                    ws,
                                    adapter,
                                    msg,
                                    allow_shell=guard.allow_shell,
                                    allow_gui=allow_gui,
                                    hud=hud,
                                    rpc_lock=rpc_lock,
                                    guard=guard,
                                    expected_epoch=queued_epoch,
                                    allow_unverified_privacy_capture=allow_unverified_privacy_capture,
                                    config_path=config_path,
                                ))
                                in_flight_rpc_tasks.add(rpc_task)
                                _sync_esc_watcher()

                                def _on_rpc_done(done: asyncio.Task[Any]) -> None:
                                    in_flight_rpc_tasks.discard(done)
                                    _sync_esc_watcher()

                                rpc_task.add_done_callback(_on_rpc_done)
                finally:
                    await _cleanup_disconnected_connection()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if controller is not None:
                    controller.notify(connected=False, last_error=f"{type(error).__name__}: {error}")
                    if controller._stop_event is not None and controller._stop_event.is_set():
                        return
                logger.warning(
                    "Desktop connection ended (%s: %s), reconnecting in %.0fs...",
                    type(error).__name__,
                    error,
                    backoff,
                )
                if controller is not None and controller._stop_event is not None:
                    try:
                        await asyncio.wait_for(controller._stop_event.wait(), timeout=backoff)
                        return
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 30.0)
    finally:
        esc_watcher.stop()
        hud.close()
        if native_hud is not None:
            native_hud.close()
        release_acting_lock(acting_lock)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="Xiaoyuan Personal Computer Node (Windows & macOS)")
    parser.add_argument("--server", default=os.environ.get("DESKTOP_SERVER_URL", ""), help="WebSocket URL, e.g. wss://host/assistant/desktop/v1/")
    parser.add_argument("--token", default=os.environ.get("DESKTOP_GATEWAY_TOKEN", ""), help="Desktop gateway bearer token from 终端节点 page")
    parser.add_argument("--node-id", default=os.environ.get("DESKTOP_NODE_ID", ""), help="Optional custom node id")
    parser.add_argument("--name", default=os.environ.get("DESKTOP_NODE_NAME", ""), help="Optional display name")
    parser.add_argument("--allow-shell", action="store_true", help="Explicitly enable run_command RPC on this machine (disabled by default)")
    parser.add_argument("--no-shell", action="store_true", help="Disable run_command RPC on this machine (default)")
    parser.add_argument("--no-gui", action="store_true", help="Disable mouse/keyboard gui_action RPC on this machine")
    parser.add_argument("--no-hud", action="store_true", help="Disable screen border and top status pill overlay during operations")
    parser.add_argument("--mode", choices=["off", "confirm", "auto"], default=os.environ.get("DESKTOP_CONTROL_MODE", "auto"), help="Initial desktop control mode (default: auto)")
    parser.add_argument("--idle-timeout", type=float, default=float(os.environ.get("DESKTOP_IDLE_TIMEOUT", "600")), help="Idle timeout seconds in confirm mode before auto-switching to off (default: 600)")
    parser.add_argument("--use-system-proxy", action="store_true", help="Follow OS/env SOCKS/HTTP proxy instead of direct connection")
    args = parser.parse_args(argv)
    if not args.server or not args.token:
        parser.error("必须通过 --server 和 --token（或环境变量 DESKTOP_SERVER_URL / DESKTOP_GATEWAY_TOKEN）提供服务地址与令牌。")
    allow_shell = bool(args.allow_shell) and not bool(args.no_shell)
    try:
        asyncio.run(run_node(
            server=args.server,
            token=args.token,
            node_id=args.node_id or None,
            name=args.name or None,
            allow_shell=allow_shell,
            allow_gui=not args.no_gui,
            use_system_proxy=args.use_system_proxy,
            show_hud=not args.no_hud,
            control_mode=args.mode,
            idle_timeout_seconds=args.idle_timeout,
        ))
    except KeyboardInterrupt:
        return 0
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
