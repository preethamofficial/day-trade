"""Broker registry. Add a new broker by implementing BrokerAdapter and registering it."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple, Type

from backend.auth.security import TokenCipher
from backend.config.settings import Settings
from backend.database.models import BrokerConnection
from backend.errors import AppError, BrokerError
from .angel_one import AngelOneAdapter
from .base import BrokerAdapter
from .groww import GrowwAdapter

ADAPTERS: Dict[str, Type[BrokerAdapter]] = {
    "groww": GrowwAdapter,
    "angel_one": AngelOneAdapter,
}

FUTURE_BROKERS: List[Dict[str, Any]] = [
    {
        "key": "future_broker",
        "name": "Add another broker",
        "status": "adapter_slot",
        "auth_flow": "depends_on_broker",
        "api_status": {
            "api_available": False,
            "reason": "More brokers can be added through the same adapter interface after official API review.",
            "live_order_submission": "unsupported",
            "order_capable": False,
        },
    }
]


def broker_names() -> List[str]:
    return list(ADAPTERS.keys())


def get_adapter_class(broker: str) -> Type[BrokerAdapter]:
    key = str(broker or "").strip().lower()
    if key not in ADAPTERS:
        raise BrokerError("Unsupported broker.", "BROKER_UNSUPPORTED", 404)
    return ADAPTERS[key]


def cipher(settings: Settings) -> TokenCipher:
    return TokenCipher(settings.encryption_key or "")


def encrypt_for_storage(settings: Settings, credentials: Dict[str, Any]) -> str:
    return cipher(settings).encrypt_json(credentials)


def decrypt_for_use(settings: Settings, encrypted: Optional[str]) -> Dict[str, Any]:
    if not encrypted:
        raise BrokerError("Broker account is not connected.", "BROKER_NOT_CONNECTED", 409)
    try:
        return cipher(settings).decrypt_json(encrypted)
    except AppError as exc:
        raise BrokerError(exc.message, "BROKER_TOKEN_UNREADABLE", 409)


def build_adapter(connection: BrokerConnection, settings: Settings,
                  transport: Optional[Callable[..., Tuple[int, str]]] = None,
                  allow_live_orders: bool = False) -> BrokerAdapter:
    cls = get_adapter_class(connection.broker)
    credentials = decrypt_for_use(settings, connection.encrypted_token)
    kwargs: Dict[str, Any] = {"transport": transport, "allow_live_orders": allow_live_orders}
    if cls is AngelOneAdapter and connection.meta_json:
        if connection.meta_json.get("client_code"):
            credentials.setdefault("client_code", connection.meta_json["client_code"])
    return cls(credentials, settings, **kwargs)


def build_adapter_from_credentials(broker: str, credentials: Dict[str, Any], settings: Settings,
                                   transport: Optional[Callable[..., Tuple[int, str]]] = None,
                                   allow_live_orders: bool = False, **kwargs: Any) -> BrokerAdapter:
    cls = get_adapter_class(broker)
    return cls(credentials, settings, transport=transport, allow_live_orders=allow_live_orders, **kwargs)


def catalog(settings: Settings) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for key, cls in ADAPTERS.items():
        status = cls.api_status(settings)
        items.append({
            "key": key,
            "name": cls.name,
            "auth_flow": cls.auth_type,
            "docs_url": cls.docs_url,
            "order_api_documented": cls.order_api_documented,
            "supported": True,
            **status,
        })
    for future in FUTURE_BROKERS:
        items.append(dict(future))
    return items
