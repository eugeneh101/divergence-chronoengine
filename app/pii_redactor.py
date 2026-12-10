"""Two-stage PII redaction pipeline (Regex local + optional Google Cloud DLP).

All logs, telemetry payloads, and persisted memory entries pass through this
module before emission or storage so raw personal data never leaks.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

_PII_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "EMAIL_ADDRESS",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "SSN",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "CREDIT_CARD",
        re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
        "[REDACTED_CARD]",
    ),
    (
        "PHONE_NUMBER",
        re.compile(
            r"(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}(?!\w)"
        ),
        "[REDACTED_PHONE]",
    ),
    (
        "API_KEY",
        re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{30,}|sk-[A-Za-z0-9]{20,})\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        "IP_ADDRESS",
        re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
        "[REDACTED_IP]",
    ),
)

_DLP_INFO_TYPES: tuple[str, ...] = (
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER",
    "CREDIT_CARD_NUMBER",
    "STREET_ADDRESS",
)


@dataclass
class RedactionResult:
    """Result returned by PII redaction."""

    text: str
    redactions_count: int = 0
    entity_types: list[str] = field(default_factory=list)
    used_cloud_dlp: bool = False


class PiiRedactor:
    """Scrubs PII with deterministic regex and optional Google Cloud DLP."""

    def __init__(
        self,
        *,
        enable_cloud_dlp: bool = False,
        project_id: str | None = None,
        dlp_client: Any | None = None,
    ) -> None:
        self._enable_cloud_dlp = enable_cloud_dlp
        self._project_id = project_id
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any | None:
        if not self._enable_cloud_dlp or not self._project_id:
            return None
        if self._dlp_client is not None:
            return self._dlp_client
        try:
            from google.cloud import dlp_v2  # type: ignore[import-not-found]

            self._dlp_client = dlp_v2.DlpServiceClient()
            return self._dlp_client
        except Exception:
            # Graceful local degradation when google-cloud-dlp or ADC is absent.
            return None

    def redact_text(self, text: str) -> RedactionResult:
        """Redact PII entities from a plain string."""
        if not text:
            return RedactionResult(text=text)

        redacted = text
        total_count = 0
        found_types: list[str] = []

        for entity_type, pattern, placeholder in _PII_PATTERNS:
            redacted, count = pattern.subn(placeholder, redacted)
            if count > 0:
                total_count += count
                if entity_type not in found_types:
                    found_types.append(entity_type)

        used_dlp = False
        dlp_client = self._get_dlp_client()
        if dlp_client is not None and self._project_id:
            try:
                parent = f"projects/{self._project_id}/locations/global"
                response = dlp_client.deidentify_content(
                    request={
                        "parent": parent,
                        "inspect_config": {
                            "info_types": [{"name": name} for name in _DLP_INFO_TYPES]
                        },
                        "deidentify_config": {
                            "info_type_transformations": {
                                "transformations": [
                                    {
                                        "primitive_transformation": {
                                            "replace_with_info_type_config": {}
                                        }
                                    }
                                ]
                            }
                        },
                        "item": {"value": redacted},
                    }
                )
                dlp_text = response.item.value
                if dlp_text != redacted:
                    redacted = dlp_text
                    total_count += 1
                    if "CLOUD_DLP" not in found_types:
                        found_types.append("CLOUD_DLP")
                used_dlp = True
            except Exception as exc:
                logger.warning(
                    "Cloud DLP unavailable; kept regex redaction result.",
                    extra={"event_type": "dlp_fallback", "error": str(exc)},
                )

        return RedactionResult(
            text=redacted,
            redactions_count=total_count,
            entity_types=found_types,
            used_cloud_dlp=used_dlp,
        )

    def redact_value(self, value: Any) -> Any:
        """Recursively scrub strings inside dicts, lists, and tuples."""
        if isinstance(value, str):
            return self.redact_text(value).text
        if isinstance(value, dict):
            return {k: self.redact_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_value(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_value(item) for item in value)
        return value


_DEFAULT_REDACTOR: PiiRedactor | None = None


def get_pii_redactor() -> PiiRedactor:
    """Return process-wide default PiiRedactor."""
    global _DEFAULT_REDACTOR
    if _DEFAULT_REDACTOR is None:
        _DEFAULT_REDACTOR = PiiRedactor()
    return _DEFAULT_REDACTOR
