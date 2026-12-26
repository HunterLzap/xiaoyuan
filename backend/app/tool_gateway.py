"""Unified Tool Gateway: schema checks, side-effect confirmations, and secret-safe execution."""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
import threading
from time import monotonic, perf_counter
from typing import Any
from uuid import UUID, uuid4

from .audit_store import redact_value
from .desktop_decider import has_floor_risk, has_hard_deny, is_fast_safe_desktop_action
from .llm import ProviderError

_WAKE_PREFIX_RE = re.compile(r"^(?:(?:小[圆元源]|xiaoyuan|小?(?:塔|太)[菲妃]|小?菲|taffy)[，,、\s]*)+", re.I)
_CONFIRM_RE = re.compile(
    r"^(?:(?:好[的呀啦]|是的|可以|那)[，,、\s]*)?"
    r"(?:好[的呀啦]|是[的啊呀]|没错|确定|确认|允许|同意|批准|可以|没问题|执行|继续|就这么[办定]|"
    r"需要|要的|嗯嗯|打开|点一下|点击|发送|输入|搞起|帮我(?:打开|点|发|弄|执行))"
    r"(?:[，,、\s]*(?:本次|这次|确认|执行|允许|操作|打开|点一下|点击|发送|输入|吧|呀|啊|啦|呢))?[吧呀啊啦呢]?[。！!，,\s]*$",
)
_DENY_RE = re.compile(
    r"(?:取消|算了|算了吧|别执行|不要执行|不用了|不需要|不要|不用|不是|不对|先别|停止执行|放弃|别开了|别点了|不用打开|不用点了|不发了|不要打开|拒绝)",
)


class SideEffectConfirmationRequired(Exception):
    def __init__(
        self,
        tool_name: str,
        summary: str,
        *,
        approval_id: str = "",
        permission: str = "write",
        arguments_preview: dict | None = None,
    ):
        self.code = "confirmation_required"
        self.tool_name = tool_name
        self.summary = summary
        self.approval_id = approval_id
        self.permission = permission
        self.arguments_preview = arguments_preview or {}
        self.message = f"该操作（{tool_name}）会修改外部状态或产生费用，参数：{summary}。确认执行吗？"
        super().__init__(self.message)


class SideEffectConfirmationDenied(Exception):
    def __init__(self, tool_name: str):
        self.code = "confirmation_denied"
        self.tool_name = tool_name
        self.message = f"你已取消执行 {tool_name}。"
        super().__init__(self.message)


def _args_digest(arguments: dict) -> str:
    canonical = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _preview_arguments(arguments: Any, secrets=()) -> Any:
    redacted = redact_value(arguments, secrets)
    if isinstance(redacted, dict):
        preview = {}
        for k, v in list(redacted.items())[:12]:
            if isinstance(v, str) and len(v) > 120:
                preview[k] = v[:117] + "..."
            else:
                preview[k] = v
        return preview
    return redacted


_PRUNE_SKIP_TOOLS = frozenset({
    "desktop_inspect_screen",
    "desktop_gui_action",
    "_load_task_tools",
    "_load_skill",
})


def prune_tool_output(
    value: Any,
    *,
    max_chars: int = 6000,
    max_list_items: int = 25,
    max_dict_keys: int = 40,
    max_str_chars: int = 1800,
    max_depth: int = 6,
) -> Any:
    """Structurally prune oversized tool payloads to bound multi-round input token cost."""
    try:
        serialized = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        serialized = str(value)
    if len(serialized) <= max_chars:
        return value

    def _walk(node: Any, depth: int) -> Any:
        if depth >= max_depth:
            text = str(node)
            return text[:200] + ("…(已折叠)" if len(text) > 200 else "")
        if isinstance(node, str):
            if len(node) <= max_str_chars:
                return node
            return node[:max_str_chars] + f"…(已截断，原长 {len(node)} 字)"
        if isinstance(node, list):
            total = len(node)
            kept = [_walk(item, depth + 1) for item in node[:max_list_items]]
            if total > max_list_items:
                kept.append({"_omitted_items": total - max_list_items})
            return kept
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            items = list(node.items())
            for k, v in items[:max_dict_keys]:
                out[str(k)] = _walk(v, depth + 1)
            if len(items) > max_dict_keys:
                out["_omitted_keys"] = len(items) - max_dict_keys
            return out
        return node

    pruned = _walk(value, 0)
    try:
        pruned_text = json.dumps(pruned, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        pruned_text = str(pruned)
    if len(pruned_text) > max_chars:
        return {
            "_pruned": True,
            "_original_chars": len(serialized),
            "preview": pruned_text[: max(400, max_chars - 120)] + "…",
        }
    if isinstance(pruned, dict):
        return {**pruned, "_pruned": True, "_original_chars": len(serialized)}
    return pruned


_SENSITIVE_APP_FAMILIES: dict[str, str] = {
    "wechat": "wechat", "微信": "wechat",
    "dingtalk": "dingtalk", "钉钉": "dingtalk",
    "feishu": "feishu", "lark": "feishu", "飞书": "feishu",
    "alipay": "payment", "支付宝": "payment", "bank": "payment", "银行": "payment", "付款": "payment", "支付": "payment",
    "1password": "credential", "keychain": "credential", "钥匙串": "credential",
    "mail": "mail", "邮件": "mail", "outlook": "mail",
    "system settings": "system_settings", "系统设置": "system_settings",
}


def _sensitive_family(tag: str) -> str:
    clean = (tag or "").strip().lower()
    if not clean:
        return ""
    return _SENSITIVE_APP_FAMILIES.get(clean, clean)


@dataclass
class _PendingAction:
    approval_id: str
    session_id: UUID
    tool_name: str
    args_digest: str
    turn_id: UUID
    summary: str
    permission: str = "write"
    arguments_preview: dict = field(default_factory=dict)
    raw_arguments: dict = field(default_factory=dict)
    created_at: float = field(default_factory=monotonic)
    expires_at: float = field(default_factory=lambda: monotonic() + 300.0)
    # Strict state machine: pending -> reserved -> dispatched -> completed | failed | unknown (or rejected | expired)
    # Legacy chat-confirm states (approved | consumed | denied | superseded) kept for backwards-compat routes.
    status: str = "pending"
    execution_status: str = "not_run"
    sensitive_tag: str = ""
    high_risk: bool = False
    canonical_node_id: str = ""
    connection_generation: int = 0
    operation_id: str = field(default_factory=lambda: uuid4().hex[:16])
    observation_id: str = ""
    frozen_target: dict = field(default_factory=dict)
    remaining_goal: str = ""
    has_remaining_steps: bool = False
    decision: str = ""

    @property
    def normalized_arguments_digest(self) -> str:
        return self.args_digest

    def to_public(self) -> dict:
        remaining = max(0, int(self.expires_at - monotonic()))
        return {
            "approval_id": self.approval_id,
            "session_id": str(self.session_id),
            "turn_id": str(self.turn_id),
            "operation_id": self.operation_id,
            "canonical_node_id": self.canonical_node_id,
            "connection_generation": self.connection_generation,
            "observation_id": self.observation_id,
            "normalized_arguments_digest": self.args_digest,
            "tool_name": self.tool_name,
            "permission": self.permission,
            "summary": self.summary,
            "arguments": self.arguments_preview,
            "status": self.status,
            "execution_status": self.execution_status,
            "high_risk": self.high_risk,
            "expires_in_seconds": remaining,
        }


@dataclass
class _SessionConfirmationState:
    pending: _PendingAction | None = None
    confirmed_for_turn: UUID | None = None
    confirmed_tool: str = ""
    confirmed_digest: str = ""
    confirmed_summary: str = ""
    confirmed_arguments: dict = field(default_factory=dict)
    confirmed_node_id: str = ""
    confirmed_generation: int = 0
    denied_for_turn: UUID | None = None
    denied_tool: str = ""
    desktop_lease_until: float = 0.0
    desktop_lease_node_id: str = ""
    steer_lease_until: float = 0.0
    sensitive_leases: dict[str, float] = field(default_factory=dict)
    sensitive_lease_nodes: dict[str, str] = field(default_factory=dict)


DESKTOP_LEASE_TOOLS = frozenset({"desktop_open", "desktop_gui_action", "desktop_set_clipboard"})
DESKTOP_CONFIRM_WINDOW_SECONDS = 600.0


class SideEffectConfirmationStore:
    """Tracks generic write/paid tool confirmation per session with atomic one-shot execution claims."""

    def __init__(self, ttl_seconds: float = 300.0):
        self.ttl_seconds = max(5.0, float(ttl_seconds))
        self._lock = threading.Lock()
        self._sessions: dict[UUID, _SessionConfirmationState] = {}
        self._approvals: dict[str, _PendingAction] = {}

    def _prune_approvals(self) -> None:
        now = monotonic()
        for item in self._approvals.values():
            if item.status == "pending" and now > item.expires_at:
                item.status = "expired"
                state = self._sessions.get(item.session_id)
                if state is not None and state.pending is item:
                    state.pending = None
        if len(self._approvals) > 512:
            for key in list(self._approvals)[: len(self._approvals) - 256]:
                self._approvals.pop(key, None)

    def begin_turn(self, session_id: UUID, turn_id: UUID, question: str) -> None:
        self._prune_approvals()
        state = self._sessions.get(session_id)
        if state is None or state.pending is None:
            return
        pending = state.pending
        if pending.turn_id == turn_id:
            return
        if monotonic() > pending.expires_at:
            pending.status = "expired"
            state.pending = None
            return
        text = _WAKE_PREFIX_RE.sub("", (question or "").strip()).strip()
        if not text:
            return
        if _DENY_RE.search(text):
            pending.status = "denied"
            state.denied_for_turn = turn_id
            state.denied_tool = pending.tool_name
            state.pending = None
            return
        if pending.status == "approved" or _CONFIRM_RE.match(text):
            was_pending = pending.status == "pending"
            pending.status = "consumed"
            state.confirmed_for_turn = turn_id
            state.confirmed_tool = pending.tool_name
            state.confirmed_digest = pending.args_digest
            state.confirmed_summary = pending.summary
            state.confirmed_arguments = dict(pending.raw_arguments)
            state.confirmed_node_id = pending.canonical_node_id
            state.confirmed_generation = pending.connection_generation
            # Voice/text confirmation of a non-sensitive, non-high-risk interactive desktop tool
            # grants the 10-minute sliding idle window; high-risk single approvals NEVER auto-grant a lease.
            if (
                was_pending
                and not pending.sensitive_tag
                and not pending.high_risk
                and pending.tool_name in DESKTOP_LEASE_TOOLS
            ):
                state.desktop_lease_until = monotonic() + DESKTOP_CONFIRM_WINDOW_SECONDS
                state.desktop_lease_node_id = (pending.canonical_node_id or "").strip()
                state.steer_lease_until = 0.0
            state.pending = None
            return
        # New unrelated question clears stale pending confirmation safely.
        pending.status = "expired"
        state.pending = None

    def authorize(
        self,
        session_id: UUID,
        turn_id: UUID,
        tool_name: str,
        arguments: dict,
        *,
        permission: str = "write",
        secrets=(),
        bypass_lease: bool = False,
        sensitive_tag: str = "",
        force_confirm: bool = False,
        canonical_node_id: str = "",
        connection_generation: int = 0,
        observation_id: str = "",
        frozen_target: dict | None = None,
        remaining_goal: str = "",
        has_remaining_steps: bool = False,
    ) -> str:
        with self._lock:
            self._prune_approvals()
            state = self._sessions.setdefault(session_id, _SessionConfirmationState())
            digest = _args_digest(arguments)
            digest_without_bound_node = ""
            if (
                state.confirmed_node_id
                and isinstance(arguments, dict)
                and arguments.get("node_id") == state.confirmed_node_id
                and "node_id" not in state.confirmed_arguments
            ):
                stripped_args = {k: v for k, v in arguments.items() if k != "node_id"}
                digest_without_bound_node = _args_digest(stripped_args)
            if (
                state.confirmed_for_turn == turn_id
                and state.confirmed_tool == tool_name
                and (state.confirmed_digest == digest or state.confirmed_digest == digest_without_bound_node)
            ):
                if state.confirmed_node_id and canonical_node_id and canonical_node_id != state.confirmed_node_id:
                    raise ProviderError(403, "approval_node_mismatch", "当前执行节点与原确认节点不一致，已拒绝执行。")
                if state.confirmed_generation and connection_generation and connection_generation != state.confirmed_generation:
                    raise ProviderError(409, "screen_changed", "电脑节点连接已重建，原确认操作已作废，未执行。")
                # Consume single-use confirmation atomically so the same turn/digest cannot execute twice.
                state.confirmed_for_turn = None
                state.confirmed_tool = ""
                state.confirmed_digest = ""
                state.confirmed_summary = ""
                state.confirmed_arguments = {}
                state.confirmed_node_id = ""
                state.confirmed_generation = 0
                return "execute"
            if state.denied_for_turn == turn_id and state.denied_tool == tool_name:
                return "denied"
            now = monotonic()
            family = _sensitive_family(sensitive_tag)
            if not force_confirm:
                if family:
                    # General desktop_lease_until NEVER bypasses high-sensitivity apps; only an explicit
                    # approve_desktop_lease granted for THIS specific sensitive app family can authorize it.
                    if tool_name in DESKTOP_LEASE_TOOLS and now < state.sensitive_leases.get(family, 0.0):
                        state.sensitive_leases[family] = now + DESKTOP_CONFIRM_WINDOW_SECONDS
                        return "execute"
                elif not bypass_lease and tool_name in DESKTOP_LEASE_TOOLS and now < state.desktop_lease_until:
                    state.desktop_lease_until = now + DESKTOP_CONFIRM_WINDOW_SECONDS
                    return "execute"
            if state.pending is not None and state.pending.status == "pending":
                state.pending.status = "superseded"
            preview = _preview_arguments(arguments, secrets)
            summary = json.dumps(preview, ensure_ascii=False)
            if len(summary) > 200:
                summary = summary[:197] + "..."
            action = _PendingAction(
                approval_id=uuid4().hex[:16],
                session_id=session_id,
                tool_name=tool_name,
                args_digest=digest,
                turn_id=turn_id,
                summary=summary,
                permission=permission,
                arguments_preview=preview if isinstance(preview, dict) else {},
                raw_arguments=dict(arguments) if isinstance(arguments, dict) else {},
                expires_at=monotonic() + self.ttl_seconds,
                sensitive_tag=family,
                high_risk=bool(force_confirm),
                canonical_node_id=str(canonical_node_id or "").strip(),
                connection_generation=int(connection_generation or 0),
                observation_id=str(observation_id or "").strip(),
                frozen_target=dict(frozen_target) if isinstance(frozen_target, dict) else {},
                remaining_goal=str(remaining_goal or "").strip()[:500],
                has_remaining_steps=bool(has_remaining_steps),
            )
            state.pending = action
            self._approvals[action.approval_id] = action
            return "ask"

    def set_remaining_steps(self, approval_id: str, *, remaining_goal: str = "", has_remaining_steps: bool = True) -> None:
        with self._lock:
            action = self._approvals.get(approval_id)
            if action is None:
                return
            action.has_remaining_steps = bool(has_remaining_steps)
            if remaining_goal:
                action.remaining_goal = str(remaining_goal).strip()[:500]

    def get_action(self, approval_id: str) -> _PendingAction | None:
        with self._lock:
            self._prune_approvals()
            return self._approvals.get(approval_id)

    def claim_for_execution(
        self,
        approval_id: str,
        decision: str,
        *,
        session_id: UUID | None = None,
        source_node_id: str | None = None,
    ) -> tuple[_PendingAction, str]:
        """Atomically transition pending -> reserved (or rejected on deny), preventing double execution."""
        with self._lock:
            self._prune_approvals()
            action = self._approvals.get(approval_id)
            if action is None:
                raise ProviderError(404, "approval_not_found", "待确认操作不存在或已过期。")
            if session_id is not None and action.session_id != session_id:
                raise ProviderError(403, "approval_session_mismatch", "该确认请求不属于当前会话。")
            clean_source_node = (source_node_id or "").strip()
            if clean_source_node and action.canonical_node_id and clean_source_node != action.canonical_node_id:
                raise ProviderError(403, "approval_node_mismatch", "该确认请求不属于当前桌面节点。")
            if action.status == "expired":
                raise ProviderError(409, "approval_expired", "该确认请求已超时，请重新发起请求。")
            if action.status != "pending":
                raise ProviderError(409, "approval_closed", f"该操作已处于 {action.status} 状态，不能重复执行。")
            state = self._sessions.setdefault(action.session_id, _SessionConfirmationState())
            if decision == "deny":
                action.status = "rejected"
                action.execution_status = "not_run"
                action.decision = "deny"
                state.desktop_lease_until = 0.0
                state.desktop_lease_node_id = ""
                state.steer_lease_until = 0.0
                state.sensitive_leases.clear()
                state.sensitive_lease_nodes.clear()
                if state.pending is action:
                    state.pending = None
                return action, "rejected"
            if decision == "approve_desktop_lease":
                if action.tool_name not in DESKTOP_LEASE_TOOLS or action.high_risk:
                    raise ProviderError(422, "lease_not_allowed", "该高风险操作只允许单次确认，不支持连续托管。")
            elif decision != "approve":
                raise ProviderError(422, "invalid_decision", "仅支持 approve、approve_desktop_lease 或 deny。")
            action.status = "reserved"
            action.decision = decision
            if state.pending is action:
                state.pending = None
            return action, "reserved"

    def mark_dispatched(self, approval_id: str) -> None:
        with self._lock:
            action = self._approvals.get(approval_id)
            if action is not None and action.status == "reserved":
                action.status = "dispatched"

    def mark_finished(
        self,
        approval_id: str,
        final_status: str,
        *,
        execution_status: str,
        grant_lease: bool = False,
    ) -> _PendingAction | None:
        with self._lock:
            action = self._approvals.get(approval_id)
            if action is None:
                return None
            action.status = final_status
            action.execution_status = execution_status
            if (
                grant_lease
                and final_status == "completed"
                and execution_status == "completed"
                and not action.high_risk
                and action.tool_name in DESKTOP_LEASE_TOOLS
            ):
                state = self._sessions.setdefault(action.session_id, _SessionConfirmationState())
                now = monotonic()
                if action.sensitive_tag:
                    state.sensitive_leases[action.sensitive_tag] = now + DESKTOP_CONFIRM_WINDOW_SECONDS
                    state.sensitive_lease_nodes[action.sensitive_tag] = (action.canonical_node_id or "").strip()
                else:
                    state.desktop_lease_until = now + DESKTOP_CONFIRM_WINDOW_SECONDS
                    state.desktop_lease_node_id = (action.canonical_node_id or "").strip()
                    state.steer_lease_until = 0.0
            return action

    def latest_for_turn(self, session_id: UUID, turn_id: UUID) -> dict | None:
        self._prune_approvals()
        state = self._sessions.get(session_id)
        if state is None or state.pending is None or state.pending.turn_id != turn_id:
            return None
        return state.pending.to_public()

    def confirmed_action(self, session_id: UUID, turn_id: UUID) -> dict | None:
        state = self._sessions.get(session_id)
        if state is None or state.confirmed_for_turn != turn_id or not state.confirmed_tool:
            return None
        out: dict[str, Any] = {
            "tool_name": state.confirmed_tool,
            "summary": state.confirmed_summary,
            "arguments": dict(state.confirmed_arguments),
        }
        if state.confirmed_node_id:
            out["node_id"] = state.confirmed_node_id
            out["canonical_node_id"] = state.confirmed_node_id
        if state.confirmed_generation:
            out["connection_generation"] = state.confirmed_generation
        return out

    def denied_action(self, session_id: UUID, turn_id: UUID) -> dict | None:
        state = self._sessions.get(session_id)
        if state is None or state.denied_for_turn != turn_id or not state.denied_tool:
            return None
        return {"tool_name": state.denied_tool}

    def has_desktop_lease(self, session_id: UUID) -> bool:
        state = self._sessions.get(session_id)
        return state is not None and monotonic() < state.desktop_lease_until

    def has_suspended_steer_lease(self, session_id: UUID) -> bool:
        state = self._sessions.get(session_id)
        return state is not None and monotonic() < state.steer_lease_until

    def suspend_general_lease(self, session_id: UUID) -> None:
        state = self._sessions.get(session_id)
        if state is None:
            return
        now = monotonic()
        if state.desktop_lease_until > now:
            state.steer_lease_until = max(state.steer_lease_until, state.desktop_lease_until)
        elif state.steer_lease_until <= now:
            state.steer_lease_until = 0.0
        state.desktop_lease_until = 0.0
        if state.pending is not None and state.pending.status == "pending":
            state.pending.status = "superseded"
            state.pending = None

    def resolve_steer(self, session_id: UUID, relation: str) -> str:
        state = self._sessions.get(session_id)
        norm = (relation or "").strip().lower()
        if state is None:
            return "continue" if norm == "continue" else "new"
        now = monotonic()
        if norm == "continue":
            if state.steer_lease_until > now:
                state.desktop_lease_until = max(state.desktop_lease_until, state.steer_lease_until)
            state.steer_lease_until = 0.0
            return "continue"
        state.steer_lease_until = 0.0
        state.desktop_lease_until = 0.0
        state.desktop_lease_node_id = ""
        state.sensitive_leases.clear()
        state.sensitive_lease_nodes.clear()
        return "new"

    def discard_steer_lease(self, session_id: UUID) -> None:
        state = self._sessions.get(session_id)
        if state is not None:
            state.steer_lease_until = 0.0

    def approval_status(self, approval_id: str) -> str | None:
        self._prune_approvals()
        action = self._approvals.get(approval_id)
        return action.status if action is not None else None

    def get(self, approval_id: str) -> dict | None:
        self._prune_approvals()
        action = self._approvals.get(approval_id)
        return action.to_public() if action is not None else None

    def decide(self, approval_id: str, decision: str, session_id: UUID | None = None) -> dict:
        self._prune_approvals()
        action = self._approvals.get(approval_id)
        if action is None:
            raise ProviderError(404, "approval_not_found", "待确认操作不存在或已过期。")
        if session_id is not None and action.session_id != session_id:
            raise ProviderError(403, "approval_session_mismatch", "该确认请求不属于当前会话。")
        if action.status == "expired":
            raise ProviderError(409, "approval_expired", "该确认请求已超时，请重新发起请求。")
        if action.status != "pending":
            raise ProviderError(409, "approval_closed", f"该操作已处于 {action.status} 状态，不能重复确认。")
        state = self._sessions.setdefault(action.session_id, _SessionConfirmationState())
        if decision == "deny":
            action.status = "denied"
            state.desktop_lease_until = 0.0
            state.desktop_lease_node_id = ""
            state.steer_lease_until = 0.0
            state.sensitive_leases.clear()
            state.sensitive_lease_nodes.clear()
            if state.pending is action:
                state.pending = None
        elif decision == "approve":
            action.status = "approved"
            state.pending = action
        elif decision == "approve_desktop_lease":
            if action.tool_name not in DESKTOP_LEASE_TOOLS or action.high_risk:
                raise ProviderError(422, "lease_not_allowed", "该操作风险较高，只允许逐次确认，不支持连续托管。")
            action.status = "approved"
            state.pending = action
            now = monotonic()
            if action.sensitive_tag:
                # Scoped exclusively to this sensitive app family (never unlocks other sensitive apps).
                state.sensitive_leases[action.sensitive_tag] = now + DESKTOP_CONFIRM_WINDOW_SECONDS
                state.sensitive_lease_nodes[action.sensitive_tag] = (action.canonical_node_id or "").strip()
            else:
                state.desktop_lease_until = now + DESKTOP_CONFIRM_WINDOW_SECONDS
                state.desktop_lease_node_id = (action.canonical_node_id or "").strip()
                state.steer_lease_until = 0.0
        else:
            raise ProviderError(422, "invalid_decision", "仅支持 approve、approve_desktop_lease 或 deny。")
        return action.to_public()

    def revoke_desktop_leases_for_node(self, node_id: str) -> None:
        clean_node = (node_id or "").strip()
        if not clean_node:
            self.revoke_all_desktop_leases()
            return
        with self._lock:
            for state in self._sessions.values():
                if not state.desktop_lease_node_id or state.desktop_lease_node_id == clean_node:
                    state.desktop_lease_until = 0.0
                    state.desktop_lease_node_id = ""
                    state.steer_lease_until = 0.0
                for fam in list(state.sensitive_leases.keys()):
                    fam_node = state.sensitive_lease_nodes.get(fam, "")
                    if not fam_node or fam_node == clean_node:
                        state.sensitive_leases.pop(fam, None)
                        state.sensitive_lease_nodes.pop(fam, None)
                if state.pending is not None and state.pending.tool_name.startswith("desktop_"):
                    pnode = (state.pending.canonical_node_id or "").strip()
                    if not pnode or pnode == clean_node:
                        if state.pending.status == "pending":
                            state.pending.status = "expired"
                        state.pending = None
                if state.confirmed_tool.startswith("desktop_"):
                    cnode = (state.confirmed_node_id or "").strip()
                    if not cnode or cnode == clean_node:
                        state.confirmed_for_turn = None
                        state.confirmed_tool = ""
                        state.confirmed_digest = ""
                        state.confirmed_summary = ""
                        state.confirmed_arguments = {}
                        state.confirmed_node_id = ""
                        state.confirmed_generation = 0
            for item in self._approvals.values():
                if item.status == "pending" and item.tool_name.startswith("desktop_"):
                    inode = (item.canonical_node_id or "").strip()
                    if not inode or inode == clean_node:
                        item.status = "expired"

    def revoke_all_desktop_leases(self) -> None:
        with self._lock:
            for state in self._sessions.values():
                state.desktop_lease_until = 0.0
                state.desktop_lease_node_id = ""
                state.steer_lease_until = 0.0
                state.sensitive_leases.clear()
                state.sensitive_lease_nodes.clear()
                if state.pending is not None and state.pending.tool_name.startswith("desktop_"):
                    if state.pending.status == "pending":
                        state.pending.status = "expired"
                    state.pending = None
                if state.confirmed_tool.startswith("desktop_"):
                    state.confirmed_for_turn = None
                    state.confirmed_tool = ""
                    state.confirmed_digest = ""
                    state.confirmed_summary = ""
                    state.confirmed_arguments = {}
                    state.confirmed_node_id = ""
                    state.confirmed_generation = 0
            for item in self._approvals.values():
                if item.status == "pending" and item.tool_name.startswith("desktop_"):
                    item.status = "expired"

    def clear_session(self, session_id: UUID) -> None:
        self._sessions.pop(session_id, None)
        for key, item in list(self._approvals.items()):
            if item.session_id == session_id:
                self._approvals.pop(key, None)


class ToolGateway:
    """Single validation, confirmation, execution, and redaction boundary for all tools."""

    def __init__(
        self,
        confirmation_store: SideEffectConfirmationStore | None = None,
        desktop_mode_getter=None,
        sensitive_guardrail_checker=None,
        desktop_decider=None,
        desktop_context_getter=None,
    ):
        self.confirmations = confirmation_store or SideEffectConfirmationStore()
        self.desktop_mode_getter = desktop_mode_getter
        self.sensitive_guardrail_checker = sensitive_guardrail_checker
        self.desktop_decider = desktop_decider
        self.desktop_context_getter = desktop_context_getter

    @staticmethod
    def definitions(registry, *, nested: bool = False, include_side_effects: bool = False) -> list[dict]:
        if registry is None:
            return []
        return registry.definitions(nested=nested, include_side_effects=include_side_effects)

    @staticmethod
    def _extract_step_indices(arguments: dict | None) -> list[int]:
        if not isinstance(arguments, dict):
            return []
        indices: list[int] = []
        raw_top = arguments.get("element_index")
        if isinstance(raw_top, int) and not isinstance(raw_top, bool):
            indices.append(raw_top)
        actions = arguments.get("actions")
        if isinstance(actions, list):
            for step in actions:
                if isinstance(step, dict):
                    raw_idx = step.get("element_index")
                    if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx not in indices:
                        indices.append(raw_idx)
        return indices

    async def authorize_desktop_action(
        self,
        name: str,
        arguments: dict | None,
        *,
        permission: str = "write",
        confirmed: bool = False,
        approval_override: bool = False,
        session_id: UUID | None = None,
        turn_id: UUID | None = None,
        secrets=(),
        remaining_goal: str = "",
    ) -> dict[str, Any]:
        """Single authoritative desktop authorization boundary shared across chat, manual API, voice, and approvals.

        Hard-blocked rules (desktop_control_off, lock/logout/force-quit hotkeys, sensitive paths, >1000 char typing)
        can NEVER be bypassed by confirmed=True or approval_override=True.
        """
        args = arguments if isinstance(arguments, dict) else {}
        node_id = str(args.get("node_id") or "").strip() or None
        confirmed_bound_node_id = ""
        if node_id is None and session_id is not None and turn_id is not None:
            confirmed_meta = self.confirmations.confirmed_action(session_id, turn_id)
            if confirmed_meta and confirmed_meta.get("tool_name") == name and confirmed_meta.get("node_id"):
                node_id = str(confirmed_meta["node_id"]).strip() or None
                confirmed_bound_node_id = node_id or ""
        desktop_mode = None
        if callable(self.desktop_mode_getter):
            try:
                desktop_mode = self.desktop_mode_getter(node_id)
            except TypeError:
                desktop_mode = self.desktop_mode_getter()
        if name in DESKTOP_LEASE_TOOLS or name == "desktop_run_command":
            if desktop_mode == "off":
                raise ProviderError(409, "desktop_control_off", "电脑操控已关闭或暂停，请先在桌面托盘恢复操控。")
        # Step 1: Unbypassable hard-deny rules apply to ALL desktop tools (read & write), even if confirmed=True.
        hard_deny = has_hard_deny(name, args)
        if hard_deny:
            raise ProviderError(403, "desktop_action_denied", hard_deny)

        action_ctx: dict[str, Any] = {}
        guardrail_hit = ""
        floor_hit = ""
        decider_risk_reason = ""
        step_indices = self._extract_step_indices(args)
        first_idx = step_indices[0] if step_indices else None
        req_obs_id = str(args.get("observation_id") or "").strip() or None
        if name in DESKTOP_LEASE_TOOLS or name == "desktop_run_command":
            if callable(self.desktop_context_getter):
                try:
                    raw_ctx = self.desktop_context_getter(
                        node_id=node_id,
                        element_index=first_idx,
                        step_indices=step_indices,
                        observation_id=req_obs_id,
                    )
                except TypeError:
                    try:
                        raw_ctx = self.desktop_context_getter(node_id=node_id, element_index=first_idx)
                    except TypeError:
                        raw_ctx = self.desktop_context_getter()
                if isinstance(raw_ctx, dict):
                    action_ctx = raw_ctx

        canonical_node_id = str(action_ctx.get("node_id") or node_id or "").strip()
        connection_generation = int(action_ctx.get("connection_generation") or 0)
        raw_actions = args.get("actions")
        gui_steps_list: list[dict[str, Any]] = []
        if name == "desktop_gui_action":
            if isinstance(raw_actions, list) and raw_actions:
                gui_steps_list = [s for s in raw_actions if isinstance(s, dict)]
            else:
                gui_steps_list = [args]
        # Never fabricate/backfill observation_id from latest screen when a coordinate/index step omitted it!
        if name == "desktop_gui_action" and not approval_override:
            from .desktop_tools import step_requires_observation_id
            has_obs_on_node = bool(str(action_ctx.get("observation_id") or "").strip())
            if has_obs_on_node:
                for step in gui_steps_list:
                    if step_requires_observation_id(step):
                        step_obs = str(step.get("observation_id") or req_obs_id or "").strip()
                        if not step_obs:
                            raise ProviderError(
                                409,
                                "screen_changed",
                                "缺少当前画面对应的 observation_id，禁止在未绑定观察的前提下生成审批或点击；"
                                "请先调用 desktop_inspect_screen 重新观察当前画面。",
                            )
        bound_obs_id = str(req_obs_id or "").strip()
        raw_step_elements = action_ctx.get("step_elements")
        step_elements_map: dict[Any, Any] = raw_step_elements if isinstance(raw_step_elements, dict) else {}
        active_win_copy = (
            dict(action_ctx.get("active_window") or {})
            if isinstance(action_ctx.get("active_window"), dict)
            else {}
        )
        frozen_targets: dict[str, dict[str, Any]] = {}
        for step_pos, step in enumerate(gui_steps_list):
            raw_el_idx = step.get("element_index")
            if isinstance(raw_el_idx, int) and not isinstance(raw_el_idx, bool):
                el_info = step_elements_map.get(raw_el_idx)
                if isinstance(el_info, dict) and el_info.get("x") is not None and el_info.get("y") is not None:
                    entry: dict[str, Any] = {
                        "element_index": raw_el_idx,
                        "element_name": str(
                            el_info.get("name") or el_info.get("title") or el_info.get("value") or ""
                        ).strip(),
                        "element_role": str(el_info.get("role") or el_info.get("control_type") or "").strip(),
                        "x": int(el_info["x"]),
                        "y": int(el_info["y"]),
                        "active_window": dict(active_win_copy),
                    }
                    if el_info.get("width") is not None and el_info.get("height") is not None:
                        entry["width"] = int(el_info["width"])
                        entry["height"] = int(el_info["height"])
                    frozen_targets[str(step_pos)] = entry

        frozen_target: dict[str, Any] = {}
        if frozen_targets:
            frozen_target = {"by_step": frozen_targets}
            # Preserve flat keys only when step 0 itself is an element_index action (single-step compatibility).
            if "0" in frozen_targets and len(gui_steps_list) == 1:
                frozen_target.update(frozen_targets["0"])
        elif len(gui_steps_list) == 1 and isinstance(gui_steps_list[0].get("element_index"), int) and (
            action_ctx.get("element_rect") or action_ctx.get("element_label")
        ):
            raw_rect = action_ctx.get("element_rect")
            rect: dict[str, Any] = raw_rect if isinstance(raw_rect, dict) else {}
            entry0 = {
                "element_name": str(action_ctx.get("element_label") or ""),
                "element_role": str(action_ctx.get("element_role") or ""),
                **{k: int(rect[k]) for k in ("x", "y", "width", "height") if k in rect},
                "active_window": dict(active_win_copy),
            }
            frozen_target = {"by_step": {"0": entry0}, **entry0}

        if approval_override:
            return {
                "authorized": True,
                "canonical_node_id": canonical_node_id,
                "connection_generation": connection_generation,
                "observation_id": bound_obs_id,
                "frozen_target": frozen_target,
                "action_ctx": action_ctx,
            }

        if permission in ("write", "paid") and name in DESKTOP_LEASE_TOOLS:
            element_label = str(action_ctx.get("element_label") or "")
            element_role = str(action_ctx.get("element_role") or "")
            step_elements = action_ctx.get("step_elements") if isinstance(action_ctx.get("step_elements"), dict) else None
            floor_hit = has_floor_risk(
                name,
                args,
                element_label=element_label,
                focused_element=action_ctx.get("focused_element"),
                active_window=action_ctx.get("active_window"),
                step_elements=step_elements,
            )
            if callable(self.sensitive_guardrail_checker):
                target_parts = []
                for key in ("target", "window", "app", "title", "url"):
                    val = str(args.get(key) or "").strip()
                    if val:
                        target_parts.append(val)
                if name == "desktop_gui_action" and args.get("action") == "focus_window":
                    val = str(args.get("text") or "").strip()
                    if val:
                        target_parts.append(val)
                target_arg = " ".join(target_parts)
                try:
                    guardrail_hit = str(self.sensitive_guardrail_checker(target=target_arg, node_id=node_id) or "")
                except TypeError:
                    guardrail_hit = str(self.sensitive_guardrail_checker(target=target_arg) or "")
            # Sandwich middle tier: only call Bocha Jev for ambiguous mutating actions;
            # timeout/error keeps fail-open to local 3-tier hard rules.
            if (
                not floor_hit
                and not is_fast_safe_desktop_action(name, args)
                and self.desktop_decider is not None
                and getattr(self.desktop_decider, "enabled", False)
            ):
                verdict = await self.desktop_decider.assess_risk(
                    tool_name=name,
                    arguments=args,
                    active_window=action_ctx.get("active_window"),
                    element_label=element_label,
                    element_role=element_role,
                )
                if not verdict.degraded and verdict.high_risk:
                    decider_risk_reason = verdict.reason or "高风险操作"

        force_confirm_reason = floor_hit or decider_risk_reason

        # Manual endpoint path (no session/turn confirmation store)
        if session_id is None or turn_id is None:
            if permission in ("write", "paid") and not confirmed:
                raise ProviderError(
                    409,
                    "tool_confirmation_required",
                    f"该操作（{name}）需要显式确认后执行。",
                )
            return {
                "authorized": True,
                "canonical_node_id": canonical_node_id,
                "connection_generation": connection_generation,
                "observation_id": bound_obs_id,
                "frozen_target": frozen_target,
                "action_ctx": action_ctx,
            }

        # Conversational path
        if permission in ("write", "paid"):
            if (
                name in DESKTOP_LEASE_TOOLS
                and desktop_mode == "auto"
                and not guardrail_hit
                and not force_confirm_reason
            ):
                return {
                    "authorized": True,
                    "canonical_node_id": canonical_node_id,
                    "connection_generation": connection_generation,
                    "observation_id": bound_obs_id,
                    "frozen_target": frozen_target,
                    "action_ctx": action_ctx,
                }
            decision = self.confirmations.authorize(
                session_id,
                turn_id,
                name,
                args,
                permission=permission,
                secrets=secrets,
                bypass_lease=bool(guardrail_hit or force_confirm_reason),
                sensitive_tag=guardrail_hit,
                force_confirm=bool(force_confirm_reason),
                canonical_node_id=canonical_node_id,
                connection_generation=connection_generation,
                observation_id=bound_obs_id,
                frozen_target=frozen_target,
                remaining_goal=remaining_goal,
            )
            if decision == "denied":
                raise SideEffectConfirmationDenied(name)
            if decision == "ask":
                pending = self.confirmations.latest_for_turn(session_id, turn_id)
                summary = pending["summary"] if pending else json.dumps(args, ensure_ascii=False)[:200]
                if floor_hit:
                    summary = f"[安全规则拦截: {floor_hit}] {summary}"
                elif decider_risk_reason:
                    summary = f"[风险审校: {decider_risk_reason}] {summary}"
                elif guardrail_hit:
                    summary = f"[高敏应用护栏: {guardrail_hit}] {summary}"
                raise SideEffectConfirmationRequired(
                    name,
                    summary,
                    approval_id=pending["approval_id"] if pending else "",
                    permission=permission,
                    arguments_preview=pending.get("arguments") if pending else None,
                )
        return {
            "authorized": True,
            "canonical_node_id": canonical_node_id,
            "confirmed_node_id": confirmed_bound_node_id,
            "connection_generation": connection_generation,
            "observation_id": bound_obs_id,
            "frozen_target": frozen_target,
            "action_ctx": action_ctx,
        }

    async def execute_manual(
        self,
        registry,
        name: str,
        arguments: dict,
        *,
        confirmed: bool = False,
        secrets=(),
        trace_out: dict | None = None,
    ) -> dict:
        if registry is None:
            raise ProviderError(404, "tool_not_found", "工具不存在或未启用。")
        tool = registry.get(name)
        if tool is None:
            raise ProviderError(404, "tool_not_found", "工具不存在或未启用。")
        permission = tool.spec.permission
        trace = trace_out if trace_out is not None else {}
        trace.clear()
        started = perf_counter()
        status, error_code = "error", None
        result = None
        if hasattr(tool, "last_exchange"):
            tool.last_exchange = None
        try:
            if name.startswith("desktop_"):
                await self.authorize_desktop_action(
                    name,
                    arguments,
                    permission=permission,
                    confirmed=confirmed,
                    secrets=secrets,
                )
            result = await registry.call(name, arguments, confirmed=confirmed, trace=trace)
            status = "ok"
            return {
                "result": redact_value(result, secrets),
                "permission": permission,
                "status": status,
                "error_code": None,
                "elapsed_ms": int((perf_counter() - started) * 1000),
                "trace": redact_value(trace, secrets),
            }
        except ProviderError as error:
            error_code = error.code
            raise
        except Exception as error:
            error_code = getattr(error, "code", None) or type(error).__name__
            raise
        finally:
            if status != "ok":
                exchange = getattr(tool, "last_exchange", None) or {}
                if exchange and not trace:
                    trace.update(exchange)
            trace["_gateway"] = {
                "permission": permission,
                "status": status,
                "error_code": error_code,
                "elapsed_ms": int((perf_counter() - started) * 1000),
            }

    async def execute_conversational(
        self,
        registry,
        *,
        name: str,
        arguments: dict,
        session_id: UUID,
        turn_id: UUID,
        secrets=(),
        trace: dict | None = None,
        remaining_goal: str = "",
    ) -> Any:
        if registry is None:
            raise ProviderError(403, "tool_not_allowed", "工具已被取消选用或停用，未执行。")
        tool = registry.get(name)
        if tool is None:
            raise ProviderError(403, "tool_not_allowed", "工具已被取消选用或停用，未执行。")
        confirmed = True
        call_args = arguments
        if name.startswith("desktop_"):
            auth_info = await self.authorize_desktop_action(
                name,
                arguments,
                permission=tool.spec.permission,
                confirmed=True,
                session_id=session_id,
                turn_id=turn_id,
                secrets=secrets,
                remaining_goal=remaining_goal,
            )
            bound_nid = str((auth_info or {}).get("confirmed_node_id") or "").strip()
            if bound_nid and isinstance(arguments, dict) and not arguments.get("node_id"):
                props = (getattr(tool.spec, "parameters", None) or {}).get("properties") or {}
                if "node_id" in props:
                    call_args = {**arguments, "node_id": bound_nid}
        elif tool.spec.permission in ("write", "paid"):
            decision = self.confirmations.authorize(
                session_id,
                turn_id,
                name,
                arguments,
                permission=tool.spec.permission,
                secrets=secrets,
                remaining_goal=remaining_goal,
            )
            if decision == "denied":
                raise SideEffectConfirmationDenied(name)
            if decision == "ask":
                pending = self.confirmations.latest_for_turn(session_id, turn_id)
                summary = pending["summary"] if pending else json.dumps(arguments, ensure_ascii=False)[:200]
                raise SideEffectConfirmationRequired(
                    name,
                    summary,
                    approval_id=pending["approval_id"] if pending else "",
                    permission=tool.spec.permission,
                    arguments_preview=pending.get("arguments") if pending else None,
                )
        result = await registry.call(name, call_args, confirmed=confirmed, trace=trace)
        redacted = redact_value(result, secrets)
        if name not in _PRUNE_SKIP_TOOLS:
            return prune_tool_output(redacted)
        return redacted


@dataclass
class TurnTraceSummary:
    trace_id: str
    session_id: str
    source: str
    voice_mode: str
    provider: str
    model: str
    user_text: str
    reply_text: str
    status: str
    audio_status: str | None = None
    error_code: str | None = None
    elapsed_ms: int = 0
    first_audio_ms: int | None = None
    asr_provider: str | None = None
    tts_provider: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost: str | None = None
    currency: str | None = None
    tool_calls: list[dict] = field(default_factory=list)
