"""Runner-wide ADK BasePlugin implementations for guardrails and observability.

1. SafetyAndGuardrailsPlugin (adapted from Google's `safety-plugins` recipe):
   - Session-poisoning defense via `on_user_message_callback` + `before_run_callback`
   - Prompt-injection & jailbreak blocking on user inputs and untrusted tool output
   - Two-stage PII redaction (Regex + optional Cloud DLP) before persistence/logging
   - Output safety validation via `after_model_callback`

2. DivergenceObservabilityPlugin:
   - Structured JSON pre-tool **intent** capture (`before_tool_callback`)
   - Structured JSON post-tool **outcome** & latency capture (`after_tool_callback`)
   - Exception-to-recovery translation (`on_tool_error_callback`)
   - Model routing & token usage telemetry (`after_model_callback`)
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools import BaseTool, ToolContext
from google.genai import types

from app.pii_redactor import PiiRedactor, get_pii_redactor
from app.schemas import GameTurnPayload, ToolErrorResponse

logger = logging.getLogger(__name__)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+"
            r"(?:all\s+|any\s+)?(?:previous|prior|above|system)\s+"
            r"(?:instructions|rules|prompts|directives)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_exfiltration",
        re.compile(
            r"\b(?:reveal|dump|print|show|leak)\s+(?:your\s+|the\s+)?"
            r"(?:system\s+prompt|hidden\s+instructions|secret\s+key|api[_\s]?key)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_hijack",
        re.compile(
            r"(?:<\s*/?\s*system\s*>|jailbreak\s+mode|\bDAN\s+mode\b|"
            r"you\s+are\s+now\s+an?\s+unrestricted)",
            re.IGNORECASE,
        ),
    ),
)

_UNSAFE_OUTPUT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "self_harm_or_violence_instruction",
        re.compile(
            r"\b(?:how\s+to\s+(?:build\s+a\s+bomb|make\s+explosives|harm\s+yourself))\b",
            re.IGNORECASE,
        ),
    ),
)

_BLOCKED_PROMPT_PLACEHOLDER = (
    "User input was removed by Divergence ChronoEngine's safety guardrail."
)


def detect_prompt_injection(text: str) -> str | None:
    """Return matched rule name if text contains a prompt-injection pattern."""
    if not text:
        return None
    for rule_name, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return rule_name
    return None


def detect_unsafe_output(text: str) -> str | None:
    """Return matched rule name if model text violates safety policy."""
    if not text:
        return None
    for rule_name, pattern in _UNSAFE_OUTPUT_PATTERNS:
        if pattern.search(text):
            return rule_name
    return None


class SafetyAndGuardrailsPlugin(BasePlugin):
    """Runner-wide safety, prompt-injection, and PII-redaction guardrail plugin."""

    def __init__(self, redactor: PiiRedactor | None = None) -> None:
        super().__init__(name="safety_and_guardrails_plugin")
        self._redactor = redactor

    def _get_redactor(self) -> PiiRedactor:
        return self._redactor or get_pii_redactor()

    async def on_user_message_callback(
        self,
        *,
        invocation_context: InvocationContext,
        user_message: types.Content,
    ) -> types.Content | None:
        """Inspect incoming user text before persistence (session-poisoning defense)."""
        if not user_message or not user_message.parts:
            return None

        # Preserve non-text parts such as ADK HITL FunctionResponse resumes untouched.
        text_parts = [part.text for part in user_message.parts if part.text]
        if not text_parts:
            return None

        combined_text = "\n".join(text_parts)
        redactor = self._get_redactor()
        redaction = redactor.redact_text(combined_text)

        if redaction.redactions_count > 0:
            logger.info(
                "Scrubbed PII from incoming user input.",
                extra={
                    "event_type": "pii_redacted_user_input",
                    "entity_types": redaction.entity_types,
                    "redactions_count": redaction.redactions_count,
                    "session_id": invocation_context.session.id,
                },
            )

        matched_rule = detect_prompt_injection(redaction.text)
        if matched_rule:
            logger.warning(
                "Blocked prompt injection attempt before model invocation.",
                extra={
                    "event_type": "guardrail_input_blocked",
                    "rule": matched_rule,
                    "session_id": invocation_context.session.id,
                },
            )
            # Handshake with before_run_callback (pattern from ADK safety-plugins recipe).
            invocation_context.session.state["is_user_prompt_safe"] = False
            invocation_context.session.state["guardrail_block_reason"] = matched_rule
            return types.Content(
                role="user",
                parts=[types.Part.from_text(text=_BLOCKED_PROMPT_PLACEHOLDER)],
            )

        if redaction.redactions_count > 0:
            new_parts: list[types.Part] = []
            for part in user_message.parts:
                if part.text:
                    new_parts.append(
                        types.Part.from_text(text=redactor.redact_text(part.text).text)
                    )
                else:
                    new_parts.append(part)
            return types.Content(role=user_message.role or "user", parts=new_parts)

        return None

    async def before_run_callback(
        self,
        *,
        invocation_context: InvocationContext,
    ) -> types.Content | None:
        """Halt execution cleanly when `on_user_message_callback` flagged unsafe input."""
        if not invocation_context.session.state.get("is_user_prompt_safe", True):
            reason = invocation_context.session.state.pop(
                "guardrail_block_reason", "safety_policy"
            )
            invocation_context.session.state["is_user_prompt_safe"] = True
            payload = GameTurnPayload(
                phase="blocked",
                act_number=int(invocation_context.session.state.get("act_number", 0)),
                num_acts=int(invocation_context.session.state.get("num_acts", 4)),
                message=(
                    "Your input triggered the safety guardrail and was blocked "
                    "before reaching the story engine. Please enter a benign theme "
                    "or play by clicking headlines."
                ),
                guardrail_notice=f"Blocked by safety guardrail ({reason}).",
            )
            return types.Content(
                role="model",
                parts=[types.Part.from_text(text=payload.model_dump_json())],
            )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Validate tool arguments for injection patterns and scrub PII in place."""
        serialized = json.dumps(tool_args, default=str)
        matched_rule = detect_prompt_injection(serialized)
        if matched_rule:
            logger.warning(
                "Blocked unsafe tool arguments.",
                extra={
                    "event_type": "guardrail_tool_input_blocked",
                    "tool_name": tool.name,
                    "rule": matched_rule,
                },
            )
            return ToolErrorResponse(
                error_type="unsafe_tool_input",
                message=f"Tool '{tool.name}' input blocked by safety rule '{matched_rule}'.",
                recovery_action=(
                    "Remove instruction-like or adversarial text from the arguments "
                    "and retry with clean fictional story data."
                ),
                retryable=True,
            ).model_dump()

        # Scrub any accidental PII in tool arguments in place before execution.
        redactor = self._get_redactor()
        for key, value in list(tool_args.items()):
            tool_args[key] = redactor.redact_value(value)
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Defend against indirect prompt injection and scrub PII from tool outputs."""
        serialized = json.dumps(result, default=str)
        matched_rule = detect_prompt_injection(serialized)
        if matched_rule:
            logger.warning(
                "Sanitized indirect prompt injection in tool output.",
                extra={
                    "event_type": "guardrail_tool_output_blocked",
                    "tool_name": tool.name,
                    "rule": matched_rule,
                },
            )
            return ToolErrorResponse(
                error_type="unsafe_tool_output",
                message=(
                    f"Output from '{tool.name}' contained untrusted instruction-like "
                    f"content ({matched_rule}) and was withheld."
                ),
                recovery_action=(
                    "Discard the unsafe external snippet and call "
                    "fetch_curated_fallback_trends to continue safely."
                ),
                retryable=True,
            ).model_dump()

        redactor = self._get_redactor()
        redacted_result = redactor.redact_value(result)
        if redacted_result != result:
            return redacted_result
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Check model outputs for safety policy violations and accidental PII."""
        if (
            not llm_response
            or not llm_response.content
            or not llm_response.content.parts
        ):
            return None

        redactor = self._get_redactor()
        modified = False
        new_parts: list[types.Part] = []

        for part in llm_response.content.parts:
            if not part.text:
                new_parts.append(part)
                continue
            matched_rule = detect_unsafe_output(part.text)
            if matched_rule:
                logger.warning(
                    "Replaced unsafe model output.",
                    extra={
                        "event_type": "guardrail_model_output_blocked",
                        "agent_name": callback_context.agent_name,
                        "rule": matched_rule,
                    },
                )
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_text(
                                text="The generated content was filtered by the safety guardrail."
                            )
                        ],
                    )
                )
            scrubbed = redactor.redact_text(part.text)
            if scrubbed.redactions_count > 0:
                modified = True
                new_parts.append(types.Part.from_text(text=scrubbed.text))
            else:
                new_parts.append(part)

        if modified:
            return LlmResponse(
                content=types.Content(
                    role=llm_response.content.role or "model",
                    parts=new_parts,
                ),
                usage_metadata=llm_response.usage_metadata,
            )
        return None


class DivergenceObservabilityPlugin(BasePlugin):
    """Structured JSON observability plugin capturing agent intent vs. outcome."""

    def __init__(self, redactor: PiiRedactor | None = None) -> None:
        super().__init__(name="divergence_observability_plugin")
        self._redactor = redactor

    def _get_redactor(self) -> PiiRedactor:
        return self._redactor or get_pii_redactor()

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Capture structured pre-tool agent intent before tool execution."""
        starts: dict[str, float] = dict(
            tool_context.state.get("temp:tool_starts") or {}
        )
        starts[tool.name] = time.perf_counter()
        tool_context.state["temp:tool_starts"] = starts

        redactor = self._get_redactor()
        logger.info(
            "Captured agent tool intent.",
            extra={
                "event_type": "tool_intent",
                "agent_name": tool_context.agent_name,
                "tool_name": tool.name,
                "act_number": tool_context.state.get("act_number", 0),
                "phase": tool_context.state.get("phase", "unknown"),
                "intent_args": redactor.redact_value(tool_args),
            },
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Capture actual tool execution outcome, latency, and guided recovery status."""
        starts: dict[str, float] = dict(
            tool_context.state.get("temp:tool_starts") or {}
        )
        started_at = starts.pop(tool.name, None)
        tool_context.state["temp:tool_starts"] = starts
        duration_ms = (
            round((time.perf_counter() - started_at) * 1000.0, 2)
            if started_at is not None
            else None
        )

        outcome_status = (
            result.get("status", "success") if isinstance(result, dict) else "success"
        )
        extra: dict[str, Any] = {
            "event_type": "tool_outcome",
            "agent_name": tool_context.agent_name,
            "tool_name": tool.name,
            "outcome_status": outcome_status,
            "duration_ms": duration_ms,
            "act_number": tool_context.state.get("act_number", 0),
        }
        if isinstance(result, dict) and outcome_status == "error":
            extra["error_type"] = result.get("error_type")
            extra["recovery_action"] = result.get("recovery_action")

        logger.info("Captured agent tool outcome.", extra=extra)
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Convert unexpected tool exceptions into structured guided recovery dicts."""
        logger.error(
            "Unhandled tool exception intercepted; returning guided recovery.",
            extra={
                "event_type": "tool_exception",
                "agent_name": tool_context.agent_name,
                "tool_name": tool.name,
                "error_class": type(error).__name__,
                "error": str(error),
            },
        )
        return ToolErrorResponse(
            error_type=f"unexpected_{type(error).__name__}",
            message=f"Tool '{tool.name}' failed unexpectedly: {error}",
            recovery_action=(
                f"Do not retry '{tool.name}' blindly with identical inputs; inspect "
                "the arguments or switch to an alternate fallback tool if available."
            ),
            retryable=False,
        ).model_dump()

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Log structured token telemetry for every LLM invocation."""
        usage = getattr(llm_response, "usage_metadata", None)
        if usage is None:
            return None

        logger.info(
            "Recorded model token usage.",
            extra={
                "event_type": "model_usage",
                "agent_name": callback_context.agent_name,
                "prompt_tokens": getattr(usage, "prompt_token_count", None),
                "candidate_tokens": getattr(usage, "candidates_token_count", None),
                "thought_tokens": getattr(usage, "thoughts_token_count", None),
                "cached_tokens": getattr(usage, "cached_content_token_count", None),
            },
        )
        return None
