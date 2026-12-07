"""Write audit_log rows on the caller's connection, so each row commits (or rolls back)
with the action it records. The hash chain is built by the database trigger.

Never put PAN, passwords, OTP codes or full contact details in `details`.
Step 7 adds the listing and verify endpoints.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import Connection, text

_INSERT = text(
    """INSERT INTO audit_log (actor_id, actor_role, action, entity, entity_id, details)
       VALUES (:actor_id, :actor_role, :action, :entity, :entity_id, CAST(:details AS jsonb))"""
)


def record(
    conn: Connection,
    *,
    action: str,
    entity: str,
    entity_id: Any = None,
    actor_id: uuid.UUID | None = None,
    actor_role: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        _INSERT,
        {
            "actor_id": actor_id,
            "actor_role": actor_role,
            "action": action,
            "entity": entity,
            "entity_id": None if entity_id is None else str(entity_id),
            "details": json.dumps(details or {}, default=str, sort_keys=True),
        },
    )
