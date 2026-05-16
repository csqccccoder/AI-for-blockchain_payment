# backend/tx_bridge.py
from __future__ import annotations
from typing import Dict, Optional
import threading

_LOCK = threading.Lock()
_INTENT_TO_TX: Dict[str, str] = {}

def set_tx_hash(intent_id: str, tx_hash: str) -> dict:
    """
    Store tx_hash for a given payment intent.
    tx_hash should be 0x-prefixed hex.
    """
    if not intent_id or not intent_id.startswith("pi_"):
        return {"ok": False, "error": "invalid_intent_id"}
    if not isinstance(tx_hash, str) or not tx_hash.startswith("0x") or len(tx_hash) < 10:
        return {"ok": False, "error": "invalid_tx_hash"}

    with _LOCK:
        _INTENT_TO_TX[intent_id] = tx_hash
    return {"ok": True, "intent_id": intent_id, "tx_hash": tx_hash}

def get_tx_hash(intent_id: str) -> dict:
    with _LOCK:
        tx = _INTENT_TO_TX.get(intent_id)
    return {"ok": tx is not None, "intent_id": intent_id, "tx_hash": tx}

def clear_tx_hash(intent_id: str) -> dict:
    with _LOCK:
        existed = intent_id in _INTENT_TO_TX
        if existed:
            _INTENT_TO_TX.pop(intent_id, None)
    return {"ok": True, "deleted": existed, "intent_id": intent_id}
