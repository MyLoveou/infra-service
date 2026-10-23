from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar

T = TypeVar("T")


class ResourcePool(ABC, Generic[T]):
    """资源池抽象基类，遵循「借 → 用 → 还 / 报废」契约。"""

    name: str = ""
    replenishable: bool = False

    @abstractmethod
    async def acquire(self, filters: dict[str, Any] | None = None, count: int = 1) -> list[T]:
        """借出资源。"""

    @abstractmethod
    async def release(self, key: str, lease_id: str = "") -> None:
        """归还资源（标记可用）。"""

    @abstractmethod
    async def invalidate(self, key: str, lease_id: str = "") -> None:
        """报废资源（从池中剔除）。"""

    @abstractmethod
    async def replenish(self, count: int = 10) -> int:
        """补量，返回本次新增数量。"""

    @abstractmethod
    async def stats(self) -> dict[str, Any]:
        """池状态。"""

    async def reap_expired(self, limit: int = 100) -> int:
        """回收过期租约，返回回收数量。"""
        return 0

    def is_usable(self, resource: T) -> bool:
        """资源是否仍可发放。"""
        return True
