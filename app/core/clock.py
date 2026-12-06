from datetime import UTC, timedelta, datetime


class Clock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class FakeClock(Clock):
    def __init__(self, start:datetime | None =None )-> None :
        self._now = start or datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    def now(self)-> datetime:
        return self._now
    def advance(self, seconds:float) -> None:
        self._now += timedelta(seconds=seconds)


def get_clock() -> Clock:
    return Clock()

