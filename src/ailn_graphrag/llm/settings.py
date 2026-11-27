"""Gateway client settings, from ``AILN_LLM_*`` variables (ported from cfr_v2, cfr LDR-0013).

Which model a key names (deployment, API version, IDaaS scope) lives in the
``models:`` section of the ee-config file (``CONFIG_PATH``), read by safechain.
Everything here is about how hard this process may push that model.

The values come from P1's ``load_settings`` (environment over ``ailn.toml``), which passes them to
``from_variables``; nothing here reads ``os.environ`` (LDR-0027).
"""

from __future__ import annotations

import types
from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any, Union, get_args, get_origin, get_type_hints


class VariableError(ValueError):
    """One or more ``AILN_LLM_*`` / ``AILN_EMBEDDING_*`` values didn't parse; ``problems`` lists them."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def _convert(raw: Any, kind: Any) -> Any:
    if get_origin(kind) in (Union, types.UnionType):  # ``float | None``
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return None
        kind = next(k for k in get_args(kind) if k is not type(None))
    if kind is bool:
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off"):
            return False
        raise ValueError(f"expected true or false, got {raw!r}")
    if kind is int:
        if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
            raise ValueError(f"expected a whole number, got {raw!r}")
        try:
            return int(str(raw).strip()) if isinstance(raw, str) else int(raw)
        except ValueError:
            raise ValueError(f"expected a whole number, got {raw!r}") from None
    if kind is float:
        if isinstance(raw, bool):
            raise ValueError(f"expected a number, got {raw!r}")
        try:
            return float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"expected a number, got {raw!r}") from None
    return str(raw).strip()


def from_variables[T](cls: type[T], variables: Mapping[str, str], values: Mapping[str, Any]) -> T:
    """Build ``cls`` from ``values`` (variable name → raw value) through ``variables`` (variable
    name → field name). Unset variables keep the field default; every bad value is reported."""
    hints = get_type_hints(cls)
    kwargs, problems = {}, []
    for variable, name in variables.items():
        if variable not in values:
            continue
        try:
            kwargs[name] = _convert(values[variable], hints[name])
        except ValueError as exc:
            problems.append(f"{variable}: {exc}")
    if problems:
        raise VariableError(problems)
    try:
        return cls(**kwargs)
    except ValueError as exc:  # a __post_init__ check across values
        raise VariableError([str(exc)]) from None


@dataclass(frozen=True)
class GatewaySettings:
    # Key under `models:` in config_gpt.yml ("3" = gpt-5 in cfr V1) and the name reported in usage.
    model_key: str = "3"
    model_id: str = "gpt-5"
    # Room for gpt-5's reasoning plus Pass 1's output (largest trial case: ~10.6k of 16k, 2026-11-03).
    max_completion_tokens: int = 32768
    temperature: float = 0.0

    # Admission, shared by every case in the worker process. The gate starts at
    # start_concurrency calls at once and doubles per round of successes up to the cap; a 429
    # halves it (cfr LDR-0032). Starting at the cap sent 32 calls at once and drew a burst of 429s.
    max_concurrency: int = 32
    start_concurrency: int = 4
    # Optional steady pacing on top of the concurrency cap; None = no pacing.
    requests_per_minute: float | None = None

    # Retries inside one call. 429s don't count as attempts; the deadline bounds them.
    max_attempts: int = 4
    backoff_base_sec: float = 2.0
    backoff_max_sec: float = 30.0
    attempt_timeout_sec: float = 360.0  # slowest Pass 1 trial call: ~129 s
    call_deadline_sec: float = 1200.0
    # Schema-invalid responses tolerated before the call fails permanently.
    invalid_output_attempts: int = 2
    # Ask Azure to enforce output_schema exactly (json_schema "strict"). Needs every property
    # listed in `required` and `additionalProperties: false` at each level, or the call is rejected.
    strict_schema: bool = False
    # Streamed answers (OQ-06): "auto" streams and falls back to whole answers once if the gateway
    # refuses streaming before the first piece; "on" never falls back; "off" always answers whole.
    stream: str = "auto"

    # A 429 pauses every call in the process: base doubling per strike, capped, never
    # shorter than the gateway's Retry-After.
    rate_limit_cooldown_sec: float = 5.0
    rate_limit_cooldown_max_sec: float = 60.0

    def __post_init__(self) -> None:
        if self.stream not in ("auto", "on", "off"):
            raise ValueError(f"AILN_LLM_STREAM is auto, on or off; got {self.stream!r}")

    def model_params(self) -> dict[str, Any]:
        """Constructor args for the safechain model (merged into its config ``model_kwargs``)."""
        return {
            "max_completion_tokens": self.max_completion_tokens,
            "temperature": self.temperature,
            # Retries and timeouts are this client's job; the openai SDK would otherwise retry
            # twice more inside every attempt, unseen by the rate gate.
            "max_retries": 0,
            "request_timeout": self.attempt_timeout_sec,
        }

    @classmethod
    def from_env(cls, env: Mapping[str, Any]) -> GatewaySettings:
        """From ``AILN_LLM_<FIELD>`` values in ``env`` (a mapping P1 builds; not ``os.environ``)."""
        return from_variables(cls, LLM_VARIABLES, env)


# Every field has a variable: AILN_LLM_ plus the field name in capitals.
LLM_VARIABLES: Mapping[str, str] = {f"AILN_LLM_{f.name.upper()}": f.name for f in fields(GatewaySettings)}
