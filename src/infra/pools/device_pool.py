from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from infra.pools.redis import RedisPool

_rng = random.SystemRandom()


@dataclass
class Device:
    device_id: str
    key: str = ""
    extra: dict | None = None
    lease_id: str = ""

    @classmethod
    def make(cls, device_id: str, extra: dict | None = None) -> Device:
        return cls(device_id=device_id, key=device_id, extra=extra)


class DevicePool(RedisPool[Device]):
    """设备池：`device_id` 等设备指纹。"""

    name = "device"
    resource_type = Device
    replenishable = True

    def matches(self, resource: Device, filters: dict[str, Any]) -> bool:
        return True

    async def replenish(self, count: int = 10) -> int:
        added = 0
        for _ in range(count):
            device = Device.make(str(_rng.randint(10**18, 10**19 - 1)))
            if await self.add(device):
                added += 1
        return added
