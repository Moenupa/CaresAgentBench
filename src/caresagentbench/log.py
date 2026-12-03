import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import wraps
from typing import Any

from rich.console import Console
from rich.logging import RichHandler

from .constants import LOG_ROOT


def get_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def get_logger(
    name: str, level: int = logging.INFO, to_file: bool = False, to_stderr: bool = False
) -> logging.Logger:
    _logger = logging.getLogger(name)
    _logger.setLevel(level)
    if not _logger.hasHandlers():
        _logger.addHandler(
            RichHandler(
                console=Console(stderr=to_stderr),
                show_path=False,
            )
        )
        _logger.propagate = False

        if to_file:
            # add a file handler for persistent logging
            LOG_ROOT.mkdir(parents=True, exist_ok=True)
            file_handler = logging.FileHandler(
                LOG_ROOT / f"{name}-{get_timestamp()}.log"
            )
            file_handler.setLevel(level)
            file_handler.setFormatter(logging.Formatter("%(levelname)s | %(message)s"))
            _logger.addHandler(file_handler)

    return _logger


logger = get_logger(__name__)


def emit_json_log(
    level: int, event: str, log: logging.Logger | None = None, **fields: Any
) -> None:
    """Emit one structured event as a single JSON dict line.

    Goes to the shared module logger unless ``log`` names another logger
    (e.g. a per-case logger with its own file handler).
    """
    record = {
        "ts": get_timestamp(),
        "level": logging.getLevelName(level),
        "event": event,
    } | fields
    (log or logger).log(level, json.dumps(record, ensure_ascii=False, default=str))


def logcall(
    summarize: Callable[[Any], dict[str, Any]],
    kind: str = "tool",
    exc_type: type[Exception] = Exception,
    get_logger: Callable[[dict[str, Any]], logging.Logger] | None = None,
):
    """Wrap a tool/prompt to emit start/end/error events for every call.

    ``get_logger`` optionally resolves the target logger from the call's
    keyword arguments (e.g. the logger of the case addressed by ``caseid``);
    it may return ``None`` to fall back to the shared module logger.
    """

    def decorate(fn):
        @wraps(fn)
        def wrapper(**kwargs):
            target = (get_logger(kwargs) if get_logger else None) or logger
            started = time.perf_counter()
            emit_json_log(
                logging.INFO,
                fn.__name__,
                log=target,
                kind=kind,
                phase="start",
                args=kwargs,
            )
            try:
                result = fn(**kwargs)
            except Exception as e:
                emit_json_log(
                    logging.ERROR,
                    fn.__name__,
                    log=target,
                    kind=kind,
                    phase="error",
                    elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
                    error=repr(e),
                )
                if isinstance(e, exc_type):
                    raise
                raise exc_type(repr(e)) from e
            emit_json_log(
                logging.INFO,
                fn.__name__,
                log=target,
                kind=kind,
                phase="end",
                elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
                result=summarize(result),
            )
            return result

        return wrapper

    return decorate
