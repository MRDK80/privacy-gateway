"""Allonym: local text protection before external processing.

Stable library imports are exposed from the top-level package, including
GatewayConfig, PreparedPayload, PrivacyGateway, PrivacyGatewayError,
RestoreContext and RestoredPayload. The lifecycle is prepare -> external
processing of protected text only -> restore -> explicit discard.
Names outside ``__all__`` are internal and may change without notice.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from allonym.exceptions import (
    ConfigurationError,
    DetectionError,
    IntegrityError,
    KeyStoreError,
    PrivacyGatewayError,
    RestoreError,
    StrictTokenError,
)

if TYPE_CHECKING:
    from allonym.facade import (
        GatewayConfig,
        PreparedPayload,
        PrivacyGateway,
        RestoreContext,
        RestoredPayload,
    )
    from allonym.image_intake import ImageFormat
    from allonym.image_ocr import ImageOCRConfig, ImageReview


_FACADE_EXPORTS = frozenset({
    "GatewayConfig", "PreparedPayload", "PrivacyGateway",
    "RestoreContext", "RestoredPayload",
})


_IMAGE_EXPORTS = {
    "ImageFormat": "allonym.image_intake",
    "ImageOCRConfig": "allonym.image_ocr",
    "ImageReview": "allonym.image_ocr",
}


def __getattr__(name: str) -> Any:
    module = "allonym.facade" if name in _FACADE_EXPORTS else _IMAGE_EXPORTS.get(name)
    if module is None:
        raise AttributeError(name)
    value = getattr(import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | _FACADE_EXPORTS | _IMAGE_EXPORTS.keys())


__version__ = "0.6.0"

__all__ = [
    "ConfigurationError",
    "DetectionError",
    "GatewayConfig",
    "ImageFormat",
    "ImageOCRConfig",
    "ImageReview",
    "IntegrityError",
    "KeyStoreError",
    "PreparedPayload",
    "PrivacyGateway",
    "PrivacyGatewayError",
    "RestoreContext",
    "RestoreError",
    "RestoredPayload",
    "StrictTokenError",
    "__version__",
]
