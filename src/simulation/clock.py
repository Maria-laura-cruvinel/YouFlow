"""relógio virtual sem bloqueio que recebe o tempo monotônico de quem o chama."""

from dataclasses import dataclass

SPEEDS = {"Normal": 10, "Rápida": 5, "Acelerada": 2}


@dataclass(frozen=True)
class Clock:
    deadline: float | None = None

    def resume(self, now: float, seconds: int) -> "Clock":
        return Clock(now + seconds)

    def pause(self) -> "Clock":
        return Clock()

    def due(self, now: float) -> bool:
        return self.deadline is not None and now >= self.deadline
