from __future__ import annotations

import re

from app.execution.models import ActionType


def build_idempotency_key(approval_id: str, action_type: ActionType | str, target_record_id: str) -> str:
    if not approval_id.strip() or not target_record_id.strip():
        raise ValueError("approval_id and target_record_id are required")
    action = action_type.value if isinstance(action_type, ActionType) else str(action_type)
    if action not in {item.value for item in ActionType}:
        raise ValueError(f"Unsupported action type: {action}")
    safe_target = re.sub(r"[^A-Za-z0-9_.:-]+", "_", target_record_id.strip())
    return f"verity:{approval_id.strip()}:{action}:{safe_target}"
