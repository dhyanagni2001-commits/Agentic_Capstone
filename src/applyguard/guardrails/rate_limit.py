import time
from dataclasses import dataclass, field
from threading import Lock


@dataclass
class RateLimiter:
    limit: int
    window_s: int
    events: dict[str, list[float]] = field(default_factory=dict)
    lock: Lock = field(default_factory=Lock, repr=False)

    def allow(self, key: str) -> bool:
        with self.lock:
            now = time.monotonic()
            active = [t for t in self.events.get(key, []) if now - t < self.window_s]
            if len(active) >= self.limit:
                return False
            self.events[key] = [*active, now]
            return True
