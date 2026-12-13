"""Runtime registry of active download tasks.

Bridges the Flask admin threads and the asyncio download workers without a
circular import: workers register their TaskNode here, the web API looks it up
to cancel a running download.
"""

from typing import Dict, Optional, Tuple

from module.app import TaskNode

_registry: Dict[Tuple[str, int], TaskNode] = {}
# Pause flags live outside the active-node registry so pausing still works if
# a task is re-enqueued and briefly has no registered node.
_paused_keys: set = set()


def _key(chat_id, message_id) -> Tuple[str, int]:
    return (str(chat_id), int(message_id))


def register(chat_id, message_id, node: TaskNode) -> None:
    _registry[_key(chat_id, message_id)] = node


def unregister(chat_id, message_id) -> None:
    _registry.pop(_key(chat_id, message_id), None)


def get(chat_id, message_id) -> Optional[TaskNode]:
    return _registry.get(_key(chat_id, message_id))


def cancel(chat_id, message_id) -> bool:
    """Signal a running download to stop. Returns True if it was active."""
    node = get(chat_id, message_id)
    if node is None:
        return False
    node.stop_transmission()
    return True


def set_paused(chat_id, message_id, paused: bool) -> bool:
    """Pause or resume one task. Returns True if it was active."""
    key = _key(chat_id, message_id)
    node = _registry.get(key)
    if paused:
        _paused_keys.add(key)
    else:
        _paused_keys.discard(key)
    if node is None:
        return False
    node.is_paused = bool(paused)
    return True


def is_paused(chat_id, message_id) -> bool:
    return _key(chat_id, message_id) in _paused_keys


def clear_paused(chat_id, message_id) -> None:
    _paused_keys.discard(_key(chat_id, message_id))


def active_keys() -> list:
    return list(_registry.keys())


def reset() -> None:
    """Clear all live task locks and pause flags on process (re)start.

    The admin "restart" button re-runs main() inside the same Python process,
    so module-level state survives. Without this, a task that was mid-download
    (or paused) before the restart keeps its stale registry entry/pause flag,
    and the resume path silently refuses to re-enqueue it -> stuck at 0%.
    """
    _registry.clear()
    _paused_keys.clear()
