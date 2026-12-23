"""Agent tools wrapping DesktopHub for cross-platform Windows & macOS control and Computer Use."""
from __future__ import annotations

from .desktop import DesktopHub, is_sensitive_path
from .llm import ProviderError
from .tools import ToolSpec

DESKTOP_CAPABILITY_SPEC = ToolSpec(
    "desktop_control",
    "连接并控制个人电脑（兼容 Windows 与 macOS）：支持看屏幕（Computer Use）、读写剪贴板、浏览与读取非敏感文件、打开应用/链接、鼠标键盘操作及确认后执行终端命令。",
    {"type": "object", "properties": {}, "additionalProperties": False},
    permission="read",
)


def _node_param() -> dict:
    return {
        "type": "string",
        "maxLength": 64,
        "description": "可选。目标电脑节点 ID、名称或系统（如 mac / windows）；省略时使用默认在线电脑。",
    }


DESKTOP_LIST_NODES_SPEC = ToolSpec(
    "desktop_list_nodes",
    "查看当前已连接或历史配对的 Windows / macOS 个人电脑节点、系统平台与屏幕分辨率。",
    {"type": "object", "properties": {}, "additionalProperties": False},
    permission="read",
)

DESKTOP_INSPECT_SCREEN_SPEC = ToolSpec(
    "desktop_inspect_screen",
    "截取当前电脑屏幕并获取前景窗口信息与分辨率；传入 question 时同时用视觉模型观察画面、回答问题或定位界面元素坐标。",
    {
        "type": "object",
        "properties": {
            "node_id": _node_param(),
            "question": {
                "type": "string",
                "maxLength": 500,
                "description": "可选。你想看屏幕上什么内容、要读什么文字，或要寻找哪个按钮/输入框的位置。",
            },
        },
        "additionalProperties": False,
    },
    permission="read",
)

DESKTOP_CLIPBOARD_GET_SPEC = ToolSpec(
    "desktop_clipboard",
    "读取目标 Windows 或 macOS 电脑当前剪贴板中的文本内容。",
    {
        "type": "object",
        "properties": {"node_id": _node_param()},
        "additionalProperties": False,
    },
    permission="read",
)

DESKTOP_LIST_DIR_SPEC = ToolSpec(
    "desktop_list_dir",
    "列出目标电脑指定目录（如桌面 ~/Desktop、下载 ~/Downloads 或指定路径）的文件与子文件夹名称及大小。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "maxLength": 500, "description": "目录路径；可用 ~ 表示用户主目录，省略则列出用户主目录。"},
            "node_id": _node_param(),
            "max_entries": {"type": "integer", "minimum": 1, "maximum": 120, "description": "最多返回条目数，默认 60。"},
        },
        "additionalProperties": False,
    },
    permission="read",
)

DESKTOP_READ_FILE_SPEC = ToolSpec(
    "desktop_read_file",
    "读取目标电脑上纯文本文件（代码、日志、Markdown、配置等）的片段。自动拒绝读取 .env、SSH 密钥等敏感凭证文件。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 500, "description": "要读取的文件路径，支持 ~。"},
            "node_id": _node_param(),
            "offset": {"type": "integer", "minimum": 0, "description": "可选起始字符偏移，默认 0。"},
            "limit": {"type": "integer", "minimum": 100, "maximum": 12000, "description": "最多读取字符数，默认 6000。"},
        },
        "required": ["path"],
        "additionalProperties": False,
    },
    permission="read",
)

DESKTOP_CLIPBOARD_SET_SPEC = ToolSpec(
    "desktop_set_clipboard",
    "写入文本到目标电脑的系统剪贴板（覆盖原有剪贴板，需用户确认）。",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": 10000, "description": "要写入剪贴板的文本。"},
            "node_id": _node_param(),
        },
        "required": ["text"],
        "additionalProperties": False,
    },
    permission="write",
)

DESKTOP_OPEN_SPEC = ToolSpec(
    "desktop_open",
    "在目标 Windows / macOS 电脑上打开应用程序、文件、目录或网址（需用户确认）。",
    {
        "type": "object",
        "properties": {
            "target": {"type": "string", "minLength": 1, "maxLength": 500, "description": "应用名（如 Safari / 记事本 / Code）、文件路径或 https:// 网址。"},
            "kind": {"type": "string", "enum": ["auto", "app", "url", "path"], "description": "目标类型，默认 auto。"},
            "node_id": _node_param(),
        },
        "required": ["target"],
        "additionalProperties": False,
    },
    permission="write",
)

DESKTOP_GUI_ACTION_SPEC = ToolSpec(
    "desktop_gui_action",
    "在目标电脑上执行 Computer Use 图形界面操控：鼠标移动/点击/双击/右键/滚轮、输入或粘贴文字、点击并输入(click_and_type)、或触发快捷键（需用户确认）。若 inspect_screen 返回 ui_elements，优先直接传 element_index 精确命中目标；多步确定连招可用 actions 数组一次提交（最多 6 步）。",
    {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["click", "double_click", "right_click", "move", "click_and_type", "type_text", "paste_text", "hotkey", "scroll", "focus_window", "wait"],
                "description": "单步 GUI 动作类型（与 actions 二选一）：click_and_type 可点击并输入；submit=true 可顺带回车。focus_window 按标题或应用名切换已打开窗口；wait 等待界面变化。",
            },
            "actions": {
                "type": "array",
                "minItems": 1,
                "maxItems": 6,
                "description": "可选多步连招数组（最多 6 步，按顺序执行，仅最后一步截屏）；每项字段与单步动作相同。",
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["click", "double_click", "right_click", "move", "click_and_type", "type_text", "paste_text", "hotkey", "scroll", "focus_window", "wait"],
                        },
                        "element_index": {"type": "integer", "minimum": 0, "maximum": 500},
                        "x": {"type": "integer", "minimum": 0, "maximum": 16000},
                        "y": {"type": "integer", "minimum": 0, "maximum": 16000},
                        "coord_space": {"type": "string", "enum": ["image", "screen", "norm1000"]},
                        "text": {"type": "string", "minLength": 1, "maxLength": 2000},
                        "wait_seconds": {"type": "number", "minimum": 0.2, "maximum": 5.0},
                        "submit": {"type": "boolean"},
                        "keys": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 1, "maxLength": 24},
                            "minItems": 1,
                            "maxItems": 5,
                        },
                        "scroll_y": {"type": "integer", "minimum": -50, "maximum": 50},
                        "observation_id": {"type": "string", "maxLength": 64},
                    },
                    "required": ["action"],
                    "additionalProperties": False,
                },
            },
            "observation_id": {
                "type": "string",
                "maxLength": 64,
                "description": "最近一次 desktop_inspect_screen 或操作返回画面对应的 observation_id；点击、click_and_type、带 element_index 或带坐标的 scroll 必须携带且与当前画面一致。",
            },
            "element_index": {
                "type": "integer",
                "minimum": 0,
                "maximum": 500,
                "description": "优先使用最近一次 desktop_inspect_screen 返回的 ui_elements[index] 索引（设置后自动定位元素中心坐标，无需填 x/y）。",
            },
            "x": {"type": "integer", "minimum": 0, "maximum": 16000, "description": "点击/移动/滚轮的目标横坐标（未指定 element_index 时使用）。"},
            "y": {"type": "integer", "minimum": 0, "maximum": 16000, "description": "点击/移动/滚轮的目标纵坐标（未指定 element_index 时使用）。"},
            "coord_space": {
                "type": "string",
                "enum": ["image", "screen", "norm1000"],
                "description": "坐标来源：screen 直接用 inspect_screen 返回的 suggested_screen_coords（最推荐）；norm1000 为视觉模型 0-1000 归一化坐标；image 为截图图像像素坐标（默认）。",
            },
            "text": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "输入类动作的文本，或 focus_window 的窗口标题或应用名。"},
            "wait_seconds": {"type": "number", "minimum": 0.2, "maximum": 5.0},
            "submit": {"type": "boolean", "description": "可选：输入完成后是否自动按下回车键（Return/Enter），如搜索框检索联系人时可设 true，聊天框只填草稿不要设 true。"},
            "keys": {
                "type": "array",
                "items": {"type": "string", "minLength": 1, "maxLength": 24},
                "minItems": 1,
                "maxItems": 5,
                "description": "当 action=hotkey 时的按键组合，如 [\"cmd\", \"c\"] 或 [\"ctrl\", \"shift\", \"esc\"]。",
            },
            "scroll_y": {"type": "integer", "minimum": -50, "maximum": 50, "description": "当 action=scroll 时的垂直滚动量（正数向上、负数向下）。"},
            "node_id": _node_param(),
        },
        "additionalProperties": False,
    },
    permission="write",
)

DESKTOP_RUN_COMMAND_SPEC = ToolSpec(
    "desktop_run_command",
    "在目标 Windows（PowerShell）或 macOS（zsh/bash）电脑上执行终端命令并返回标准输出（高风险写操作，必须经过用户确认）。",
    {
        "type": "object",
        "properties": {
            "command": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "要执行的单条终端命令。"},
            "cwd": {"type": "string", "maxLength": 500, "description": "可选工作目录，默认用户主目录。"},
            "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 30, "description": "超时秒数，默认 10 秒，上限 30 秒。"},
            "node_id": _node_param(),
        },
        "required": ["command"],
        "additionalProperties": False,
    },
    permission="write",
)

DESKTOP_TASK_SCOPE_NAME = "desktop_task_scope"
DESKTOP_NOTE_NAME = "desktop_note"

DESKTOP_NOTE_SPEC = ToolSpec(
    DESKTOP_NOTE_NAME,
    "在超长电脑任务中更新置顶工作便签（≤500字），用于跨步记住查到的关键数据、已完成阶段清单与待办；历史轮次压缩时该便签永久置顶不丢失。",
    {
        "type": "object",
        "properties": {
            "content": {
                "type": "string",
                "minLength": 1,
                "maxLength": 600,
                "description": "最新的置顶便签全文（覆盖旧便签，建议用短条目记录阶段进度与关键中间数据）。",
            },
        },
        "required": ["content"],
        "additionalProperties": False,
    },
    permission="read",
)

DESKTOP_TASK_SCOPE_SPEC = ToolSpec(
    DESKTOP_TASK_SCOPE_NAME,
    "在电脑任务进行中收到用户中途补充或改口时声明与原任务的关系：仍在原任务已授权范围微调/续跑传 continue；切换全新任务或明确放弃原任务传 new。",
    {
        "type": "object",
        "properties": {
            "relation": {
                "type": "string",
                "enum": ["continue", "new"],
                "description": "continue 表示仍在原任务已授权范围内微调或续做；new 表示切换为全新任务或已放弃原任务。",
            },
        },
        "required": ["relation"],
        "additionalProperties": False,
    },
    permission="read",
)


class _DesktopBaseTool:
    def __init__(self, hub: DesktopHub):
        self.hub = hub

    @staticmethod
    async def _rpc_call(conn, action: str, params: dict, *, timeout: float, trace: dict | None = None) -> dict:
        exp_epoch = trace.get("expected_exec_epoch") if isinstance(trace, dict) else None
        exp_gen = trace.get("expected_connection_generation") if isinstance(trace, dict) else None
        if exp_epoch is not None or exp_gen is not None:
            try:
                return await conn.rpc(
                    action,
                    params,
                    timeout=timeout,
                    expected_epoch=exp_epoch,
                    expected_generation=exp_gen,
                )
            except TypeError:
                pass
        return await conn.rpc(action, params, timeout=timeout)

    async def _consume_after_screenshot(
        self, conn, out: dict, trace: dict | None,
    ) -> dict:
        after_shot = out.pop("after_screenshot", None)
        if not isinstance(after_shot, dict):
            return out
        if hasattr(self.hub, "ingest_after_screenshot_async"):
            ingested = await self.hub.ingest_after_screenshot_async(conn, after_shot)
        else:
            ingested = self.hub.ingest_after_screenshot(conn, after_shot)
        if ingested.get("active_window") or "active_window" not in out:
            out["active_window"] = ingested.get("active_window") or {}
        if ingested.get("focused_element") is not None or "focused_element" not in out:
            out["focused_element"] = ingested.get("focused_element")
        out["ui_elements"] = ingested.get("ui_elements") or []
        out["som_annotated"] = ingested["som_annotated"]
        out["captured_at"] = ingested["captured_at"]
        out["screenshot_url"] = ingested["screenshot_url"]
        if ingested.get("observation_id"):
            out["observation_id"] = ingested["observation_id"]
        if ingested.get("privacy_guard_status"):
            out["privacy_guard_status"] = ingested["privacy_guard_status"]
        if "screen_changed" in ingested:
            out["screen_changed"] = ingested["screen_changed"]
        if ingested.get("password_fields_redacted"):
            out["password_fields_redacted"] = ingested["password_fields_redacted"]
        if isinstance(trace, dict) and trace.get("direct_vision"):
            frame = self.hub.latest_vision_frame(conn.node_id)
            if frame is not None:
                trace["vision_image"] = frame
        return out


class DesktopListNodesTool(_DesktopBaseTool):
    spec = DESKTOP_LIST_NODES_SPEC

    async def run(self, arguments, *, trace=None):
        return {
            "default_node_id": self.hub.default_node_id,
            "online_count": len(self.hub.active),
            "nodes": self.hub.list_nodes(),
        }


class DesktopInspectScreenTool(_DesktopBaseTool):
    spec = DESKTOP_INSPECT_SCREEN_SPEC

    async def run(self, arguments, *, trace=None):
        q = (arguments.get("question") or "").strip() or (
            "请简明描述当前前台窗口最主要的界面结构、可见菜单/搜索结果卡片/联系人列表与输入框，"
            "并对关键可点击目标给出坐标框 [x1, y1, x2, y2]。"
        )
        direct_vision = bool(isinstance(trace, dict) and trace.get("direct_vision"))
        result = await self.hub.inspect_screen(
            node_id=arguments.get("node_id"),
            question="" if direct_vision else q,
            analyze_vision=not direct_vision,
            include_som=True,
        )
        if isinstance(trace, dict) and (direct_vision or trace.get("preview_requested")):
            frame = self.hub.latest_vision_frame(result.get("node_id"))
            if frame is not None:
                if direct_vision:
                    trace["vision_image"] = frame
                url = frame.get("data_url")
                if (trace.get("preview_requested") and frame.get("som_annotated")
                        and frame.get("captured_at") == result.get("captured_at")
                        and isinstance(url, str) and len(url) <= 350 * 1024
                        and url.startswith(("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,"))):
                    trace["preview_image_url"] = url
        return result


class DesktopClipboardGetTool(_DesktopBaseTool):
    spec = DESKTOP_CLIPBOARD_GET_SPEC

    async def run(self, arguments, *, trace=None):
        conn = self.hub.resolve_node(arguments.get("node_id"))
        res = await conn.rpc("clipboard_get", {}, timeout=10.0)
        return {"node_id": conn.node_id, "node_name": conn.name, "os": conn.os_name, **res}


class DesktopListDirTool(_DesktopBaseTool):
    spec = DESKTOP_LIST_DIR_SPEC

    async def run(self, arguments, *, trace=None):
        path = str(arguments.get("path") or "~").strip() or "~"
        if is_sensitive_path(path):
            raise ProviderError(403, "access_denied", "为保护电脑凭证与私钥安全，禁止访问该目录。")
        conn = self.hub.resolve_node(arguments.get("node_id"))
        res = await conn.rpc(
            "list_dir",
            {"path": path, "max_entries": int(arguments.get("max_entries") or 60)},
            timeout=15.0,
        )
        return {"node_id": conn.node_id, "node_name": conn.name, "os": conn.os_name, **res}


class DesktopReadFileTool(_DesktopBaseTool):
    spec = DESKTOP_READ_FILE_SPEC

    async def run(self, arguments, *, trace=None):
        path = str(arguments["path"]).strip()
        if is_sensitive_path(path):
            raise ProviderError(403, "access_denied", "为保护 .env、私钥与凭证安全，禁止读取该文件。")
        conn = self.hub.resolve_node(arguments.get("node_id"))
        res = await conn.rpc(
            "read_file",
            {
                "path": path,
                "offset": int(arguments.get("offset") or 0),
                "limit": int(arguments.get("limit") or 6000),
            },
            timeout=15.0,
        )
        return {"node_id": conn.node_id, "node_name": conn.name, "os": conn.os_name, **res}


class DesktopClipboardSetTool(_DesktopBaseTool):
    spec = DESKTOP_CLIPBOARD_SET_SPEC

    async def run(self, arguments, *, trace=None):
        conn = self.hub.resolve_node(arguments.get("node_id"))
        res = await self._rpc_call(conn, "clipboard_set", {"text": arguments["text"]}, timeout=10.0, trace=trace)
        return {"node_id": conn.node_id, "node_name": conn.name, "os": conn.os_name, **res}


class DesktopOpenTool(_DesktopBaseTool):
    spec = DESKTOP_OPEN_SPEC

    async def run(self, arguments, *, trace=None):
        target = str(arguments["target"]).strip()
        if is_sensitive_path(target):
            raise ProviderError(403, "access_denied", "禁止直接打开敏感凭证文件。")
        conn = self.hub.resolve_node(arguments.get("node_id"))
        res = await self._rpc_call(
            conn,
            "open",
            {"target": target, "kind": arguments.get("kind") or "auto", "capture_after": True},
            timeout=15.0,
            trace=trace,
        )
        has_after = isinstance(res.get("after_screenshot"), dict)
        out = {
            "node_id": conn.node_id,
            "node_name": conn.name,
            "os": conn.os_name,
            **res,
            "next_step_note": (
                "应用/目标已触发启动并已附带操作后画面与控件树，请直接核对前景窗口与元素，无需重复截图。"
                if has_after else
                "应用/目标已触发启动，请调用 desktop_inspect_screen 确认其窗口已真实前置并定位输入框或按钮，不要只打开应用就停下。"
            ),
        }
        return await self._consume_after_screenshot(conn, out, trace)


_OBSERVATION_REQUIRED_ACTIONS = frozenset({"click", "double_click", "right_click", "click_and_type"})


def step_requires_observation_id(step: dict) -> bool:
    """Plan 3.0.1 mandatory observation_id whitelist/blacklist."""
    action = str(step.get("action") or "").strip().lower()
    if action in _OBSERVATION_REQUIRED_ACTIONS:
        return True
    if step.get("element_index") is not None:
        return True
    if action == "scroll" and (step.get("x") is not None or step.get("y") is not None):
        return True
    return False


class DesktopGuiActionTool(_DesktopBaseTool):
    spec = DESKTOP_GUI_ACTION_SPEC

    def _validate_step(self, step: dict) -> None:
        action = step.get("action")
        if not action:
            raise ProviderError(422, "tool_arguments", "desktop_gui_action 必须提供 action 或 actions。")
        element_index = step.get("element_index")
        x = step.get("x")
        y = step.get("y")
        needs_coords = action in {"click", "double_click", "right_click", "move", "click_and_type"}
        if needs_coords and element_index is None and (x is None or y is None):
            raise ProviderError(422, "tool_arguments", f"GUI 动作 {action} 必须提供 element_index 或 (x, y) 坐标。")
        if action in {"type_text", "paste_text", "click_and_type"} and not step.get("text"):
            raise ProviderError(422, "tool_arguments", f"{action} 必须提供 text 参数。")
        if action == "focus_window" and not str(step.get("text") or "").strip():
            raise ProviderError(422, "tool_arguments", "focus_window 必须提供窗口标题或应用名。")
        if action == "hotkey" and not step.get("keys"):
            raise ProviderError(422, "tool_arguments", "hotkey 必须提供 keys 按键数组。")

    def _build_step_payload(
        self,
        conn,
        step: dict,
        *,
        capture_after: bool,
        bind_observation: bool = True,
        top_observation_id: str | None = None,
        frozen_target: dict | None = None,
    ) -> tuple[dict, int | None, int | None, dict | None]:
        self._validate_step(step)
        action = step["action"]
        element_index = step.get("element_index")
        x = step.get("x")
        y = step.get("y")
        matched_element = None
        req_obs_id = str(step.get("observation_id") or top_observation_id or "").strip() or None
        requires_obs = step_requires_observation_id(step)
        obs = None
        if requires_obs or req_obs_id:
            if hasattr(self.hub, "resolve_observation"):
                obs = self.hub.resolve_observation(conn, req_obs_id, required=requires_obs)
            elif requires_obs and not req_obs_id:
                raise ProviderError(409, "screen_changed", "缺少当前画面对应的 observation_id。")

        if action in {"focus_window", "wait"}:
            scr_x = scr_y = None
        elif (
            element_index is not None
            and isinstance(frozen_target, dict)
            and frozen_target.get("x") is not None
            and frozen_target.get("y") is not None
        ):
            # Executing an approved element_index step: use its frozen coordinates/geometry,
            # never re-resolve against a newer screen and never apply it to a pure-coordinate step.
            scr_x = int(frozen_target["x"])
            scr_y = int(frozen_target["y"])
            matched_element = {
                "name": str(frozen_target.get("element_name") or ""),
                "role": str(frozen_target.get("element_role") or ""),
                "x": scr_x,
                "y": scr_y,
                **({"width": int(frozen_target["width"]), "height": int(frozen_target["height"])}
                   if frozen_target.get("width") is not None and frozen_target.get("height") is not None else {}),
            }
        elif element_index is not None:
            scr_x, scr_y, matched_element = self.hub.resolve_ui_element(
                conn,
                int(element_index),
                observation_id=obs.observation_id if obs is not None else req_obs_id,
            )
        else:
            default_space_fn = getattr(self.hub, "default_coord_space", None)
            default_space = str(default_space_fn()) if callable(default_space_fn) else "image"
            coord_space = str(step.get("coord_space") or default_space)
            scr_x, scr_y = self.hub.convert_coordinates(conn, x, y, coord_space=coord_space, observation=obs)
        payload: dict = {"action": action, "capture_after": capture_after}
        if bind_observation and action not in {"focus_window", "wait"}:
            obs_win = (
                dict(obs.active_window)
                if obs is not None and isinstance(obs.active_window, dict)
                else getattr(conn, "last_observation_window", None)
            )
            if isinstance(obs_win, dict) and (obs_win.get("app") or obs_win.get("process")):
                payload["expected_window"] = dict(obs_win)
            bound_obs_id = obs.observation_id if obs is not None else (req_obs_id or getattr(conn, "last_observation_id", ""))
            if bound_obs_id:
                payload["observation_id"] = bound_obs_id
        if scr_x is not None and scr_y is not None:
            payload["x"] = scr_x
            payload["y"] = scr_y
        if isinstance(matched_element, dict):
            el_name = str(matched_element.get("name") or "").strip()
            el_role = str(matched_element.get("role") or "").strip()
            if el_name:
                payload["element_name"] = el_name
            if el_role:
                payload["element_role"] = el_role
            if matched_element.get("x") is not None and matched_element.get("y") is not None:
                rect: dict[str, int] = {"x": int(matched_element["x"]), "y": int(matched_element["y"])}
                if matched_element.get("width") is not None and matched_element.get("height") is not None:
                    rect["width"] = int(matched_element["width"])
                    rect["height"] = int(matched_element["height"])
                payload["target_rect"] = rect
        if action == "wait":
            payload["wait_seconds"] = step.get("wait_seconds", 1.5)
        if "text" in step:
            payload["text"] = step["text"]
        if "keys" in step:
            payload["keys"] = step["keys"]
        if "scroll_y" in step:
            payload["scroll_y"] = int(step["scroll_y"])
        if step.get("submit") is not None:
            payload["submit"] = bool(step["submit"])
        return payload, scr_x, scr_y, matched_element

    @staticmethod
    def _action_signature(steps: list[dict], coords: dict | None) -> str:
        parts = []
        for s in steps:
            act = str(s.get("action") or "")
            keys = "+".join(str(k) for k in (s.get("keys") or ()))
            el_idx = s.get("element_index")
            txt = str(s.get("text") or "")[:32]
            parts.append(f"{act}:{el_idx}:{keys}:{txt}:{s.get('scroll_y')}")
        c_part = f"@{coords.get('x')},{coords.get('y')}" if isinstance(coords, dict) else ""
        return "|".join(parts) + c_part

    def _apply_change_feedback(self, conn, out: dict, steps: list[dict]) -> dict:
        action_names = {str(s.get("action") or "") for s in steps}
        interactive = bool(action_names - {"wait", "move"})
        if not interactive or "screen_changed" not in out:
            return out
        sig = self._action_signature(steps, out.get("screen_coords"))
        if out["screen_changed"] is False:
            prev_sig = getattr(conn, "last_gui_action_sig", "")
            prev_cnt = int(getattr(conn, "repeat_no_change_count", 0) or 0)
            streak = (prev_cnt + 1) if (prev_sig == sig) else 1
            conn.last_gui_action_sig = sig
            conn.repeat_no_change_count = streak
            if streak >= 2:
                out["repeat_no_change_warning"] = True
                out["next_step_note"] = (
                    f"警告：已连续 {streak} 次执行相同操作且屏幕与焦点均无变化，请勿重复相同操作或宣称已完成；"
                    "请更换目标坐标/控件索引、先聚焦目标窗口，或向用户说明当前界面限制。"
                )
            else:
                out["next_step_note"] = (
                    "注意：本次操作后屏幕画面与焦点未检测到明显变化，请勿直接认定操作已生效；"
                    "请对照最新画面与 ui_elements 核实目标位置，必要时换用 element_index 或调整坐标。"
                )
        else:
            conn.last_gui_action_sig = sig
            conn.repeat_no_change_count = 0
        return out

    async def run(self, arguments, *, trace=None):
        batch = arguments.get("actions")
        if isinstance(batch, list) and batch:
            steps = batch[:6]
        elif arguments.get("action"):
            steps = [arguments]
        else:
            raise ProviderError(422, "tool_arguments", "desktop_gui_action 必须提供 action 或 actions。")
        for step in steps:
            self._validate_step(step)
        conn = self.hub.resolve_node(arguments.get("node_id"))
        top_obs_id = str(arguments.get("observation_id") or "").strip() or None
        raw_frozen = trace.get("frozen_target") if isinstance(trace, dict) else None
        frozen_by_step = (
            raw_frozen.get("by_step")
            if isinstance(raw_frozen, dict) and isinstance(raw_frozen.get("by_step"), dict)
            else None
        )

        def _frozen_for_step(step_idx: int, step_dict: dict) -> dict | None:
            if step_dict.get("element_index") is None:
                return None
            if frozen_by_step is not None:
                cand = frozen_by_step.get(str(step_idx))
                return cand if isinstance(cand, dict) else None
            if step_idx == 0 and isinstance(raw_frozen, dict) and raw_frozen.get("x") is not None:
                return raw_frozen
            return None

        if len(steps) == 1:
            step = steps[0]
            payload, scr_x, scr_y, matched_element = self._build_step_payload(
                conn,
                step,
                capture_after=True,
                top_observation_id=top_obs_id,
                frozen_target=_frozen_for_step(0, step),
            )
            try:
                res = await self._rpc_call(conn, "gui_action", payload, timeout=15.0, trace=trace)
            except ProviderError as err:
                if getattr(err, "partial_side_effect", False) and hasattr(conn, "invalidate_observations"):
                    conn.invalidate_observations()
                raise
            has_after = isinstance(res.get("after_screenshot"), dict)
            out = {
                "node_id": conn.node_id,
                "node_name": conn.name,
                "os": conn.os_name,
                "screen_coords": {"x": scr_x, "y": scr_y} if scr_x is not None and scr_y is not None else None,
                **res,
                "after_screenshot_captured": has_after,
                "next_step_note": (
                    "已附带操作后画面与最新控件树，请直接核对当前窗口与元素，无需重复截图。"
                    if has_after else (
                        "请根据 active_window 和 focused_element 核对当前界面。"
                        if step["action"] in {"focus_window", "wait"} else
                        "底层键鼠信号已发送（focused_element 为即时回读结果）；在向用户说‘已找到/已输入/已完成’之前，"
                        "如聚焦元素尚未确认匹配，请再调用 desktop_inspect_screen 截图核实画面确实达到目标。"
                    )
                ),
            }
            if matched_element is not None:
                out["matched_element"] = matched_element
            out = await self._consume_after_screenshot(conn, out, trace)
            return self._apply_change_feedback(conn, out, steps)

        # Multi-step batch: validate all steps before firing, only capture screenshot on the final step.
        prepared = [
            self._build_step_payload(
                conn,
                step,
                capture_after=(idx == len(steps) - 1),
                bind_observation=(idx == 0),
                top_observation_id=top_obs_id,
                frozen_target=_frozen_for_step(idx, step),
            )
            for idx, step in enumerate(steps)
        ]
        completed = 0
        last_res: dict = {}
        last_coords = None
        last_matched = None
        # Carry original window + target metadata across the ENTIRE micro-combo batch so later clicks,
        # pastes, or Return hotkeys cannot silently re-anchor onto a drifted window/control — even when
        # step 0 is `wait`.
        batch_expected_window = None
        anchor_obs = None
        if top_obs_id and hasattr(conn, "get_observation"):
            anchor_obs = conn.get_observation(top_obs_id)
        if anchor_obs is not None and isinstance(anchor_obs.active_window, dict) and (
            anchor_obs.active_window.get("app") or anchor_obs.active_window.get("process")
        ):
            batch_expected_window = dict(anchor_obs.active_window)
        else:
            last_obs_win = getattr(conn, "last_observation_window", None)
            if isinstance(last_obs_win, dict) and (last_obs_win.get("app") or last_obs_win.get("process")):
                batch_expected_window = dict(last_obs_win)
            elif prepared and isinstance(prepared[0][0].get("expected_window"), dict):
                batch_expected_window = dict(prepared[0][0]["expected_window"])

        prev_target_meta: dict = {}
        had_prior_input_or_click = False
        for idx, (payload, scr_x, scr_y, matched_element) in enumerate(prepared):
            if batch_expected_window is not None and "expected_window" not in payload and payload.get("action") not in {"focus_window", "wait"}:
                payload["expected_window"] = dict(batch_expected_window)
            if payload.get("action") in {"click", "double_click", "click_and_type"}:
                prev_target_meta = {
                    k: payload[k]
                    for k in ("expected_window", "element_name", "element_role", "target_rect", "x", "y")
                    if k in payload
                }
            elif payload.get("action") in {"type_text", "paste_text", "hotkey"}:
                if prev_target_meta:
                    for k, v in prev_target_meta.items():
                        if k not in payload and k not in {"x", "y"}:
                            payload[k] = v
                    if "target_rect" not in payload and "x" in prev_target_meta and "y" in prev_target_meta:
                        payload["target_rect"] = {"x": prev_target_meta["x"], "y": prev_target_meta["y"]}
                elif payload.get("action") == "hotkey" and isinstance(last_res.get("focused_element"), dict):
                    # Standalone type_text/paste_text -> hotkey(Return) batch: carry observed focus to Return check.
                    foc = last_res["focused_element"]
                    if foc.get("name"):
                        payload.setdefault("element_name", str(foc["name"]))
                    if foc.get("role"):
                        payload.setdefault("element_role", str(foc["role"]))
                    if foc.get("x") is not None and foc.get("y") is not None:
                        rect = {"x": int(foc["x"]), "y": int(foc["y"])}
                        if foc.get("width") is not None and foc.get("height") is not None:
                            rect["width"] = int(foc["width"])
                            rect["height"] = int(foc["height"])
                        payload.setdefault("target_rect", rect)
                if payload.get("action") == "hotkey" and had_prior_input_or_click:
                    raw_keys = payload.get("keys")
                    norm_keys = [str(k).strip().lower() for k in (raw_keys or ()) if str(k).strip()]
                    if len(norm_keys) == 1 and norm_keys[0] in {"return", "enter"}:
                        payload["require_target_verify"] = True
            try:
                last_res = await self._rpc_call(conn, "gui_action", payload, timeout=15.0, trace=trace)
            except ProviderError as err:
                partial_in_step = bool(getattr(err, "partial_side_effect", False))
                total_done = completed + (int(getattr(err, "completed_steps", 0) or 0) if partial_in_step else 0)
                if completed > 0 or partial_in_step:
                    err.partial_side_effect = True
                    err.completed_steps = total_done
                    if hasattr(conn, "invalidate_observations"):
                        conn.invalidate_observations()
                err.message = f"多步连招在第 {idx + 1}/{len(prepared)} 步中断（已完成 {completed} 步）：{err.message}"
                raise
            completed += 1
            if payload.get("action") in {"click", "double_click", "click_and_type", "type_text", "paste_text"}:
                had_prior_input_or_click = True
            if payload.get("action") in {"type_text", "paste_text"} and not prev_target_meta:
                foc = last_res.get("focused_element")
                if isinstance(foc, dict) and foc:
                    prev_target_meta = {
                        **({"expected_window": dict(batch_expected_window)} if batch_expected_window else {}),
                        **({"element_name": str(foc["name"])} if foc.get("name") else {}),
                        **({"element_role": str(foc["role"])} if foc.get("role") else {}),
                    }
                    if foc.get("x") is not None and foc.get("y") is not None:
                        rect = {"x": int(foc["x"]), "y": int(foc["y"])}
                        if foc.get("width") is not None and foc.get("height") is not None:
                            rect["width"] = int(foc["width"])
                            rect["height"] = int(foc["height"])
                        prev_target_meta["target_rect"] = rect
            last_coords = {"x": scr_x, "y": scr_y} if scr_x is not None and scr_y is not None else last_coords
            if matched_element is not None:
                last_matched = matched_element
        has_after = isinstance(last_res.get("after_screenshot"), dict)
        out = {
            "node_id": conn.node_id,
            "node_name": conn.name,
            "os": conn.os_name,
            "batch_steps_total": len(prepared),
            "batch_steps_completed": completed,
            "screen_coords": last_coords,
            **last_res,
            "after_screenshot_captured": has_after,
            "next_step_note": (
                f"已完成 {completed}/{len(prepared)} 步连招并附带最新画面与控件树，请直接核对界面状态。"
                if has_after else
                f"已完成 {completed}/{len(prepared)} 步连招，请核对当前窗口状态。"
            ),
        }
        if last_matched is not None:
            out["matched_element"] = last_matched
        out = await self._consume_after_screenshot(conn, out, trace)
        return self._apply_change_feedback(conn, out, steps)


class DesktopRunCommandTool(_DesktopBaseTool):
    spec = DESKTOP_RUN_COMMAND_SPEC

    async def run(self, arguments, *, trace=None):
        command = str(arguments["command"]).strip()
        cwd = str(arguments.get("cwd") or "").strip()
        if cwd and is_sensitive_path(cwd):
            raise ProviderError(403, "access_denied", "禁止在敏感目录中执行命令。")
        conn = self.hub.resolve_node(arguments.get("node_id"))
        timeout = min(30, max(1, int(arguments.get("timeout_seconds") or 10)))
        res = await self._rpc_call(
            conn,
            "run_command",
            {"command": command, "cwd": cwd or None, "timeout_seconds": timeout},
            timeout=float(timeout + 5),
            trace=trace,
        )
        return {"node_id": conn.node_id, "node_name": conn.name, "os": conn.os_name, **res}


class DesktopTaskScopeTool:
    """Turn-scoped helper declaring whether a mid-task steer continues or replaces the prior goal."""

    spec = DESKTOP_TASK_SCOPE_SPEC

    def __init__(self, confirmations=None, session_id=None, on_resolve=None):
        self.confirmations = confirmations
        self.session_id = session_id
        self.on_resolve = on_resolve

    async def run(self, arguments, *, trace=None):
        relation = str((arguments or {}).get("relation") or "").strip().lower()
        if relation not in {"continue", "new"}:
            raise ProviderError(422, "tool_arguments", "relation 必须为 continue 或 new。")
        resolved = relation
        if self.confirmations is not None and self.session_id is not None:
            resolved = self.confirmations.resolve_steer(self.session_id, relation)
        if callable(self.on_resolve):
            self.on_resolve(resolved)
        lease_active = bool(
            self.confirmations is not None
            and self.session_id is not None
            and self.confirmations.has_desktop_lease(self.session_id)
        )
        return {
            "ok": True,
            "relation": resolved,
            "lease_active": lease_active,
            "note": (
                "已恢复原任务 10 分钟普通桌面租约，可继续执行（高敏应用仍按类别单独确认）。"
                if resolved == "continue" and lease_active else
                "已按新任务作废原有桌面租约，后续写入或敏感操作将重新确认。"
                if resolved == "new" else
                "已标记继续原任务，当前无活跃免问租约。"
            ),
        }


class DesktopNoteTool:
    """Turn-scoped pinned scratchpad so long-running desktop tasks never lose key facts across compaction."""

    spec = DESKTOP_NOTE_SPEC

    async def run(self, arguments, *, trace=None):
        content = str((arguments or {}).get("content") or "").strip()
        if not content:
            raise ProviderError(422, "tool_arguments", "desktop_note 的 content 不能为空。")
        note = content[:600]
        if isinstance(trace, dict) and callable(trace.get("set_desktop_note")):
            trace["set_desktop_note"](note)
        return {
            "ok": True,
            "note": note,
            "length": len(note),
            "pinned": True,
        }


DESKTOP_SPECS = (
    DESKTOP_CAPABILITY_SPEC,
    DESKTOP_LIST_NODES_SPEC,
    DESKTOP_INSPECT_SCREEN_SPEC,
    DESKTOP_CLIPBOARD_GET_SPEC,
    DESKTOP_LIST_DIR_SPEC,
    DESKTOP_READ_FILE_SPEC,
    DESKTOP_CLIPBOARD_SET_SPEC,
    DESKTOP_OPEN_SPEC,
    DESKTOP_GUI_ACTION_SPEC,
    DESKTOP_RUN_COMMAND_SPEC,
    DESKTOP_NOTE_SPEC,
)
DESKTOP_BUILTIN_NAMES = {spec.name for spec in DESKTOP_SPECS}


def build_desktop_tools(hub: DesktopHub | None):
    if hub is None:
        return []
    return [
        DesktopListNodesTool(hub),
        DesktopInspectScreenTool(hub),
        DesktopClipboardGetTool(hub),
        DesktopListDirTool(hub),
        DesktopReadFileTool(hub),
        DesktopClipboardSetTool(hub),
        DesktopOpenTool(hub),
        DesktopGuiActionTool(hub),
        DesktopRunCommandTool(hub),
        DesktopNoteTool(),
    ]
