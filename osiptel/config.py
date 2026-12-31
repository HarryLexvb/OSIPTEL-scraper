"""The single source of effective configuration.

Non-secret options come from the command line. Proxy credentials come only
from environment variables.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from osiptel.models import ConfigError

SITE_URL = "https://checatuslineas.osiptel.gob.pe/"

MAX_WORKERS = 4
MIN_INTERVAL_FLOOR = 2.0
MAX_RETRIES = 5
RESUME_POLICIES = ("all", "pending", "never")


@dataclass(frozen=True)
class ProxySettings:
    server: str
    username: str | None = None
    password: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Settings:
    workers: int = 1
    min_interval: float = 10.0  # seconds between query starts, all workers together
    timeout: float = 60.0
    challenge_timeout: float = 180.0
    retries: int = 2
    retry_delay: float = 5.0
    budget_mb: float | None = None
    estimated_kb_per_query: float = 550.0  # an assumption, not a measurement
    resume: str = "all"
    headless: bool = False
    shutdown_timeout: float = 30.0
    max_consecutive_failures: int = 5
    max_pages: int = 1000
    proxy: ProxySettings | None = None

    def __post_init__(self) -> None:
        numbers = (
            ("--min-interval", self.min_interval),
            ("--timeout", self.timeout),
            ("--challenge-timeout", self.challenge_timeout),
            ("--retry-delay", self.retry_delay),
            ("--budget-mb", self.budget_mb),
            ("--estimated-kb-per-query", self.estimated_kb_per_query),
            ("--shutdown-timeout", self.shutdown_timeout),
        )
        for name, value in numbers:
            if value is not None and not math.isfinite(value):
                raise ConfigError(f"{name} must be a finite number")
        checks = (
            (1 <= self.workers <= MAX_WORKERS, f"--workers must be 1..{MAX_WORKERS}"),
            (
                self.min_interval >= MIN_INTERVAL_FLOOR,
                f"--min-interval must be at least {MIN_INTERVAL_FLOOR} seconds",
            ),
            (self.timeout > 0, "--timeout must be positive"),
            (self.challenge_timeout > 0, "--challenge-timeout must be positive"),
            (0 <= self.retries <= MAX_RETRIES, f"--retries must be 0..{MAX_RETRIES}"),
            (self.budget_mb is None or self.budget_mb > 0, "--budget-mb must be positive"),
            (self.estimated_kb_per_query > 0, "--estimated-kb-per-query must be positive"),
            (self.resume in RESUME_POLICIES, f"--resume must be one of {RESUME_POLICIES}"),
            (self.retry_delay >= 0, "--retry-delay cannot be negative"),
            (self.shutdown_timeout >= 0, "--shutdown-timeout cannot be negative"),
            (self.max_consecutive_failures >= 1, "--max-consecutive-failures must be >= 1"),
            (self.max_pages >= 1, "--max-pages must be >= 1"),
        )
        for ok, message in checks:
            if not ok:
                raise ConfigError(message)


def proxy_from_env(env: Mapping[str, str]) -> ProxySettings | None:
    server = env.get("OSIPTEL_PROXY_SERVER", "").strip()
    username = env.get("OSIPTEL_PROXY_USERNAME", "").strip() or None
    password = env.get("OSIPTEL_PROXY_PASSWORD", "") or None
    if not server:
        if username or password:
            raise ConfigError("Proxy credentials are set but OSIPTEL_PROXY_SERVER is not")
        return None
    malformed = "OSIPTEL_PROXY_SERVER must look like http://host:port"
    try:
        parts = urlsplit(server)
        _ = parts.port  # reading it validates the port
    except ValueError:
        raise ConfigError(malformed) from None
    if parts.scheme not in ("http", "https", "socks5") or not parts.hostname:
        raise ConfigError(malformed)
    if parts.username or parts.password:
        raise ConfigError(
            "Put proxy credentials in OSIPTEL_PROXY_USERNAME and OSIPTEL_PROXY_PASSWORD, "
            "not in the server URL"
        )
    if bool(username) != bool(password):
        raise ConfigError("Set both proxy username and password, or neither")
    return ProxySettings(server=server, username=username, password=password)


def secrets_of(settings: Settings) -> list[str]:
    """Values that must never reach a log or an error message."""
    proxy = settings.proxy
    if proxy is None:
        return []
    return [value for value in (proxy.password, proxy.username) if value]


def redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        text = text.replace(secret, "[redacted]")
    return text
