"""Track each agent's position in a MIMIC replay and handle retries."""

from asyncio import Lock
from dataclasses import dataclass, field
from secrets import token_urlsafe
from time import monotonic
from typing import Self

from fastmcp.exceptions import ToolError

from .replay import ADMINISTERED_STATUSES, Presentation, Record, Replay

SESSION_TTL_S = 30 * 60
MAX_SESSIONS = 1_000
PURGE_EVERY_S = 30
TOKEN_LEN = 4

RESUME_TODO = (
    "Review the available records and call resume with the token, "
    "your proposed treatment or decision to defer, and your rationale."
)
FINAL_TODO = "Review the final records and end the workflow."


@dataclass(frozen=True)
class PatientStep:
    """The current clinical information and the agent's next action."""

    as_of: str
    previous_as_of: str | None
    presentation: Presentation | None
    new_records: tuple[Record, ...]
    token: str | None
    todo: str

    @classmethod
    def from_replay(cls, replay: Replay, step: int, token: str | None) -> Self:
        """Render one replay step as returned to the agent.

        Args:
            replay: The replay being walked.
            step: Zero-based position on the replay clock.
            token: Credential for the next submission, or None when finished.

        Returns:
            The step payload.
        """
        return cls(
            as_of=replay.times[step].isoformat(),
            previous_as_of=replay.times[step - 1].isoformat() if step else None,
            presentation=replay.presentation if step == 0 else None,
            new_records=replay.new_records(step),
            token=token,
            todo=RESUME_TODO if token is not None else FINAL_TODO,
        )


@dataclass(frozen=True)
class Prediction:
    """The agent's submitted treatment and reasoning."""

    treatment: str
    rationale: str


@dataclass(frozen=True)
class ResumeResult:
    """The committed prediction, documented ground truth, and next step."""

    prediction: Prediction
    ground_truth: tuple[Record, ...]
    next_step: PatientStep
    done: bool

    @classmethod
    def from_step(
        cls,
        prediction: Prediction,
        step: PatientStep,
        done: bool,
        orders: tuple[Record, ...] = (),
    ) -> Self:
        """Build a result with documented orders and administrations.

        Args:
            prediction: The committed prediction.
            step: The step being revealed.
            done: Whether the replay has reached its final step.
            orders: Medication orders placed at the answered decision step.

        Returns:
            The resume payload.
        """
        return cls(
            prediction=prediction,
            ground_truth=(
                *orders,
                *(
                    record
                    for record in step.new_records
                    if record.medication_status in ADMINISTERED_STATUSES
                ),
            ),
            next_step=step,
            done=done,
        )


@dataclass(frozen=True)
class CachedResume:
    """The last consumed token and the response it committed."""

    token: str
    result: ResumeResult


@dataclass
class Session:
    """Mutable replay progress for a single logical session."""

    sid: str
    replay: Replay
    token: str | None
    touched: float
    step: int = 0
    last: CachedResume | None = None
    lock: Lock = field(default_factory=Lock)

    @classmethod
    def open(cls, replay: Replay, now: float) -> Self:
        """Start a replay at admission with a fresh token.

        Args:
            replay: The replay to walk.
            now: Monotonic timestamp used for expiry.

        Returns:
            A session positioned at the admission step.
        """
        sid = token_urlsafe(TOKEN_LEN)
        return cls(
            sid=sid,
            replay=replay,
            token=f"{sid}.{token_urlsafe(TOKEN_LEN)}",
            touched=now,
        )

    def current_step(self) -> PatientStep:
        """Return the step the agent is currently answering."""
        return PatientStep.from_replay(self.replay, self.step, self.token)

    def submit(self, token: str, prediction: Prediction) -> ResumeResult:
        """Commit one prediction, or replay the most recent identical submission.

        Args:
            token: Token from the step being answered.
            prediction: Treatment and rationale to commit.

        Returns:
            The committed result with the next step.

        Raises:
            ToolError: If the token is stale or the prediction conflicts with
                the one already committed for this token.
        """
        if self.last is not None and token == self.last.token:
            if prediction != self.last.result.prediction:
                raise ToolError(
                    "A different prediction was already committed for this token."
                )
            return self.last.result
        if token != self.token:
            raise ToolError(
                "Stale or invalid token. Use the token from the current patient step."
            )

        following = self.step + 1
        done = following == len(self.replay.times) - 1
        next_token = None if done else f"{self.sid}.{token_urlsafe(TOKEN_LEN)}"
        step = PatientStep.from_replay(self.replay, following, next_token)
        result = ResumeResult.from_step(
            prediction, step, done, self.replay.orders_at(self.step)
        )
        self.step = following
        self.token = next_token
        self.last = CachedResume(token, result)
        return result


class ReplaySessions:
    """Own the sessions for one server lifespan on its event loop."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._last_purge = float("-inf")

    def _purge_expired(self, now: float) -> None:
        for sid, session in list(self._sessions.items()):
            if now - session.touched >= SESSION_TTL_S and not session.lock.locked():
                del self._sessions[sid]
        self._last_purge = now

    def start(self, replay: Replay) -> PatientStep:
        """Create an independent replay and return the admission step.

        Args:
            replay: The replay to walk.

        Returns:
            The admission step with a fresh token.

        Raises:
            ToolError: If too many sessions are open.
        """
        now = monotonic()
        if (
            now - self._last_purge >= PURGE_EVERY_S
            or len(self._sessions) >= MAX_SESSIONS
        ):
            self._purge_expired(now)
        if len(self._sessions) >= MAX_SESSIONS:
            raise ToolError("Too many open replays. Retry later.")

        session = Session.open(replay, now)
        self._sessions[session.sid] = session
        return session.current_step()

    async def resume(self, token: str, prediction: Prediction) -> ResumeResult:
        """Commit one prediction, or replay the most recent identical submission.

        Args:
            token: Token from the current patient step.
            prediction: Treatment and rationale to commit.

        Returns:
            The committed result with the next step.

        Raises:
            ToolError: If the token is malformed, stale, expired, or conflicts
                with a different prediction for the same token.
        """
        sid = _session_id(token)
        now = monotonic()
        if now - self._last_purge >= PURGE_EVERY_S:
            self._purge_expired(now)
        session = self._sessions.get(sid)
        if session is None:
            raise ToolError(
                "Unknown or expired replay. Call start to open a new replay."
            )

        async with session.lock:
            now = monotonic()
            if (
                self._sessions.get(sid) is not session
                or now - session.touched >= SESSION_TTL_S
            ):
                raise ToolError(
                    "Unknown or expired replay. Call start to open a new replay."
                )
            result = session.submit(token, prediction)
            session.touched = now
            return result


def _session_id(token: str) -> str:
    """Return the session ID encoded in a token, validating its shape.

    Raises:
        ToolError: If the token is not ``<session id>.<nonce>``.
    """
    sid, separator, nonce = token.partition(".")
    if not sid or not separator or not nonce:
        raise ToolError("Use the token from the current patient step.")
    return sid
