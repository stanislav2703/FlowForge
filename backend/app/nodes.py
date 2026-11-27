import asyncio
import operator
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Literal, cast
from uuid import UUID

import httpx
import jmespath
from pydantic import Field, field_validator

from app.core import Settings
from app.graph import Model, NodeType
from app.outbound import NodeFailure, request

type SecretLookup = Callable[[UUID, str], Awaitable[str]]
type Expression = Annotated[str, Field(min_length=1, max_length=512)]


@dataclass
class Context:
    input: object
    client: httpx.AsyncClient
    settings: Settings
    secret: SecretLookup
    attempt: int


@dataclass(frozen=True)
class Result:
    output: object
    port: str = "out"


class NoConfig(Model):
    pass


class HttpConfig(Model):
    url: str = Field(min_length=1, max_length=2048)
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    headers: dict[str, str] = Field(default_factory=dict, max_length=24)
    query: dict[str, str] = Field(default_factory=dict, max_length=24)
    body: object = None
    timeout: float = Field(default=5, ge=0.1, le=30)
    max_attempts: int = Field(default=3, ge=1, le=5)
    credential_id: UUID | None = None
    report_failure: bool = False

    @field_validator("headers")
    @classmethod
    def safe_headers(cls, headers: dict[str, str]) -> dict[str, str]:
        denied = {
            "authorization",
            "cookie",
            "proxy-authorization",
            "host",
            "content-length",
            "transfer-encoding",
            "connection",
            "accept-encoding",
            "expect",
            "upgrade",
        }
        if denied.intersection(name.lower() for name in headers):
            raise ValueError("Reserved header")
        return headers


class ConditionConfig(Model):
    path: Expression
    operation: Literal["eq", "ne", "gt", "lt", "ge", "le", "contains", "exists"] = "eq"
    value: object = None

    @field_validator("path")
    @classmethod
    def expression(cls, path: str) -> str:
        validate_expression(path)
        return path


class TransformConfig(Model):
    expression: Expression | None = None
    mapping: dict[str, Expression] = Field(default_factory=dict, max_length=40)

    @field_validator("expression")
    @classmethod
    def expression_syntax(cls, value: str | None) -> str | None:
        if value is not None:
            validate_expression(value)
        return value

    @field_validator("mapping")
    @classmethod
    def mapping_syntax(cls, value: dict[str, str]) -> dict[str, str]:
        for expression in value.values():
            validate_expression(expression)
        return value


class TelegramConfig(Model):
    credential_id: UUID
    chat_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=4096)


def validate_expression(expression: str) -> None:
    try:
        jmespath.compile(expression)
    except (jmespath.exceptions.JMESPathError, RecursionError):
        raise ValueError("Invalid JMESPath expression") from None


def search(path: str, value: object) -> object:
    try:
        return jmespath.search(path, value)
    except (jmespath.exceptions.JMESPathError, TypeError, ValueError, RecursionError):
        raise NodeFailure("invalid_expression_result") from None


def interpolate(value: str, context: Context) -> str:
    def replacement(match: re.Match[str]) -> str:
        result = search(match[1].strip(), context.input)
        return "" if result is None else str(result)

    return re.sub(r"\{\{\s*([^{}]{1,512})\s*\}\}", replacement, value)


def redact(value: object, secret: str) -> object:
    if isinstance(value, str):
        return value.replace(secret, "[redacted]") if secret else value
    if isinstance(value, list):
        return [redact(item, secret) for item in value]
    if isinstance(value, dict):
        return {redact(key, secret): redact(item, secret) for key, item in value.items()}
    return value


async def trigger(config: Model, context: Context) -> Result:
    return Result(context.input)


async def merge(config: Model, context: Context) -> Result:
    return Result(context.input)


async def condition(config: Model, context: Context) -> Result:
    cfg = cast(ConditionConfig, config)
    left = search(cfg.path, context.input)
    right = cfg.value
    operations: dict[str, Callable[..., bool]] = {
        "eq": operator.eq,
        "ne": operator.ne,
        "gt": operator.gt,
        "lt": operator.lt,
        "ge": operator.ge,
        "le": operator.le,
        "contains": operator.contains,
    }
    try:
        outcome = (
            left is not None
            if cfg.operation == "exists"
            else operations[cfg.operation](left, right)
        )
    except TypeError:
        outcome = False
    return Result(context.input, "true" if outcome else "false")


async def transform(config: Model, context: Context) -> Result:
    cfg = cast(TransformConfig, config)
    value = search(cfg.expression, context.input) if cfg.expression else context.input
    if cfg.mapping:
        value = {key: search(expression, value) for key, expression in cfg.mapping.items()}
    return Result(value)


async def http(config: Model, context: Context) -> Result:
    cfg = cast(HttpConfig, config)
    headers = dict(cfg.headers)
    secret = ""
    if cfg.credential_id:
        secret = await context.secret(cfg.credential_id, "api_key")
        headers["Authorization"] = f"Bearer {secret}"
    try:
        async with asyncio.timeout(cfg.timeout):
            result = await request(
                context.client, context.settings, cfg.method, cfg.url, headers, cfg.query, cfg.body
            )
        status = cast(int, result["status"])
        if status >= 300:
            raise NodeFailure(
                f"http_{status}",
                retryable=status in (429, 502, 503, 504),
                output=redact(result, secret),
            )
    except (TimeoutError, NodeFailure) as exc:
        failure = exc if isinstance(exc, NodeFailure) else NodeFailure("timeout", retryable=True)
        if cfg.report_failure and (not failure.retryable or context.attempt >= max_attempts(cfg)):
            response = failure.output if isinstance(failure.output, dict) else {}
            return Result({**response, "ok": False, "error": failure.code})
        raise failure from None
    result["ok"] = True
    return Result(redact(result, secret))


async def telegram(config: Model, context: Context) -> Result:
    cfg = cast(TelegramConfig, config)
    token = await context.secret(cfg.credential_id, "telegram")
    if not re.fullmatch(r"[0-9]{1,20}:[A-Za-z0-9_-]{8,100}", token):
        raise NodeFailure("invalid_telegram_credential")
    base = "http://demo-upstreams:8001" if context.settings.demo else "https://api.telegram.org"
    chat = interpolate(cfg.chat_id, context)
    message = interpolate(cfg.text, context)
    if not chat or not message or len(chat) > 128 or len(message) > 4096:
        raise NodeFailure("invalid_telegram_message")
    result = await request(
        context.client,
        context.settings,
        "POST",
        f"{base}/bot{token}/sendMessage",
        {},
        {},
        {"chat_id": chat, "text": message},
        telegram=True,
    )
    body = result.get("body")
    if result["status"] != 200 or not isinstance(body, dict) or body.get("ok") is not True:
        raise NodeFailure("telegram_rejected")
    return Result({"sent": True})


def max_attempts(config: Model) -> int:
    if isinstance(config, HttpConfig) and config.method == "GET":
        return config.max_attempts
    return 1


@dataclass(frozen=True)
class Spec:
    title: str
    category: str
    description: str
    config: type[Model]
    handle: Callable[[Model, Context], Awaitable[Result]]
    inputs: tuple[str, ...] = ("in",)
    outputs: tuple[str, ...] = ("out",)
    version: int = 1

    def metadata(self, identifier: str) -> dict[str, object]:
        return {
            "type": identifier,
            "title": self.title,
            "category": self.category,
            "description": self.description,
            "version": self.version,
            "inputs": self.inputs,
            "outputs": self.outputs,
            "config_schema": self.config.model_json_schema(),
        }


REGISTRY = {
    "manual": Spec(
        "Manual Trigger", "Trigger", "Start a run with JSON input.", NoConfig, trigger, ()
    ),
    "webhook": Spec(
        "Webhook Trigger", "Trigger", "Accept an authenticated POST.", NoConfig, trigger, ()
    ),
    "http": Spec("HTTP Request", "Integration", "Call a registered upstream.", HttpConfig, http),
    "condition": Spec(
        "Condition",
        "Logic",
        "Choose a branch from a JSON predicate.",
        ConditionConfig,
        condition,
        outputs=("true", "false"),
    ),
    "transform": Spec("Transform", "Logic", "Map JSON with JMESPath.", TransformConfig, transform),
    "merge": Spec(
        "Merge", "Logic", "Collect active branch outputs in graph order.", NoConfig, merge
    ),
    "telegram": Spec("Telegram", "Integration", "Send a text message.", TelegramConfig, telegram),
}
GRAPH_TYPES: dict[str, NodeType] = dict(REGISTRY)
