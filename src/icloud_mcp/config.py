"""Configuration for the iCloud MCP server.

Everything is read from environment variables (a local ``.env`` file is loaded
first). The two secrets can also come from files (see ``_secret``). The server is stateless: nothing here is mutated per request except the
transport-dependent defaults set once at startup by ``server.main()``.
"""

import logging
import os
import sys

from dotenv import load_dotenv

load_dotenv()


def _env_bool(name: str, default: bool | None = None) -> bool | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _secret(name: str) -> str | None:
    """Read a secret from the file named by ``<name>_FILE``, else from ``name`` itself.

    A file keeps the secret out of ``docker inspect`` and the process environment. If the
    variable is set but the file can't be read or is empty, startup fails: falling back
    silently would hide a broken deployment.
    """
    path = os.getenv(f"{name}_FILE")
    if not path:
        return os.getenv(name) or None
    try:
        with open(path, encoding="utf-8") as f:
            value = f.read().strip()
    except OSError as e:
        raise ValueError(f"{name}_FILE: can't read {path}: {e.strerror}") from e
    if not value:
        raise ValueError(f"{name}_FILE: {path} is empty")
    return value


def _local_timezone_name() -> str:
    """Best-effort IANA name of the machine's timezone (falls back to UTC)."""
    tz = os.getenv("TZ")
    if tz and "/" in tz:
        return tz
    try:
        target = os.readlink("/etc/localtime")
        marker = "zoneinfo/"
        if marker in target:
            return target.split(marker, 1)[1]
    except OSError:
        pass
    return "UTC"


ALL_CATEGORIES = frozenset({"calendar", "contacts", "email"})


def _parse_categories(raw: str | None) -> frozenset[str]:
    """Parse ICLOUD_ENABLED_CATEGORIES ("calendar,contacts,email"; "mail" is an alias for email)."""
    if raw is None or not raw.strip():
        return ALL_CATEGORIES
    result = set()
    for item in raw.split(","):
        name = item.strip().lower()
        if not name:
            continue
        if name == "mail":
            name = "email"
        if name not in ALL_CATEGORIES:
            raise ValueError(
                f"Unknown category {item.strip()!r} in ICLOUD_ENABLED_CATEGORIES; "
                f"use any of {', '.join(sorted(ALL_CATEGORIES))}"
            )
        result.add(name)
    if not result:
        raise ValueError("ICLOUD_ENABLED_CATEGORIES must enable at least one category")
    return frozenset(result)


class Config:
    """Server configuration, loaded once from the environment."""

    # iCloud endpoints
    CALDAV_SERVER: str = os.getenv("CALDAV_SERVER", "https://caldav.icloud.com")
    CARDDAV_SERVER: str = os.getenv("CARDDAV_SERVER", "https://contacts.icloud.com")
    IMAP_SERVER: str = os.getenv("IMAP_SERVER", "imap.mail.me.com")
    IMAP_PORT: int = int(os.getenv("IMAP_PORT", "993"))

    # MCP transport
    MCP_SERVER_HOST: str = os.getenv("MCP_SERVER_HOST", "0.0.0.0")
    MCP_SERVER_PORT: int = int(os.getenv("PORT", os.getenv("MCP_SERVER_PORT", "8000")))
    MCP_SERVER_PATH: str = os.getenv("MCP_SERVER_PATH", "/mcp")
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()

    # Mail folders (iCloud names; discovered via IMAP special-use flags when possible)
    DRAFTS_FOLDER: str = os.getenv("DRAFTS_FOLDER", "Drafts")

    # Which tool groups to expose: any of calendar, contacts, email (alias: mail).
    ENABLED_CATEGORIES: frozenset[str] = _parse_categories(os.getenv("ICLOUD_ENABLED_CATEGORIES"))

    # How rich text stored in iCloud fields (event notes/location, contact notes)
    # is returned: "markdown" keeps links/emphasis/lists, "text" renders to plain
    # text, "raw" leaves it untouched.
    HTML_MODE: str = os.getenv("ICLOUD_HTML_MODE", "markdown").strip().lower()

    # HTTP hardening. MCP_AUTH_TOKEN is mandatory for the HTTP transport and is
    # required on every MCP request as ``Authorization: Bearer <token>`` or
    # ``X-MCP-Token: <token>``.
    MCP_AUTH_TOKEN: str | None = _secret("MCP_AUTH_TOKEN")

    # Size limits
    EMAIL_BODY_MAX_CHARS: int = int(os.getenv("EMAIL_BODY_MAX_CHARS", "20000"))
    # Draft recipients (email_save_draft) must match one of these entries when set:
    # full addresses or domains ("@example.com").
    EMAIL_SEND_ALLOWLIST: frozenset[str] = frozenset(
        x.strip().lower() for x in os.getenv("EMAIL_SEND_ALLOWLIST", "").split(",") if x.strip()
    )

    # Calendar defaults
    # Subscribed (webcal/ICS) calendars. iCloud does not expose which calendars are
    # shown in the Calendar app (that is a per-device setting), so selection is config:
    # INCLUDE limits to the named subscriptions, EXCLUDE removes named ones (case-insensitive,
    # exact name, comma-separated). ALLOW_PRIVATE permits feed hosts on private addresses.
    SUBSCRIPTIONS_INCLUDE: frozenset[str] = frozenset(
        x.strip().lower() for x in os.getenv("ICLOUD_SUBSCRIPTIONS_INCLUDE", "").split(",") if x.strip()
    )
    SUBSCRIPTIONS_EXCLUDE: frozenset[str] = frozenset(
        x.strip().lower() for x in os.getenv("ICLOUD_SUBSCRIPTIONS_EXCLUDE", "").split(",") if x.strip()
    )
    SUBSCRIPTIONS_ALLOW_PRIVATE: bool = bool(_env_bool("ICLOUD_SUBSCRIPTIONS_ALLOW_PRIVATE", False))

    DEFAULT_TIMEZONE: str = os.getenv("DEFAULT_TIMEZONE") or _local_timezone_name()

    # Local filesystem access for attachments (save downloaded attachments).
    # ``None`` means "decide by transport":
    # enabled for stdio (the server runs on the user's machine), disabled for HTTP.
    LOCAL_FILES: bool | None = _env_bool("ICLOUD_MCP_LOCAL_FILES", None)
    LOCAL_FILES_ROOT: str | None = os.getenv("ICLOUD_MCP_LOCAL_FILES_ROOT") or None

    # The one account this server serves (the only source of credentials)
    FALLBACK_EMAIL: str | None = os.getenv("ICLOUD_EMAIL") or None
    FALLBACK_PASSWORD: str | None = _secret("ICLOUD_APP_SPECIFIC_PASSWORD")


config = Config()


def configure_logging(level: str | None = None) -> None:
    """Send all logs to stderr. stdout is reserved for the stdio MCP transport."""
    logging.basicConfig(
        level=getattr(logging, (level or config.LOG_LEVEL), logging.INFO),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )
    # Third-party libraries are chatty at INFO/DEBUG.
    for noisy in ("caldav", "urllib3", "niquests", "httpx", "imapclient"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
