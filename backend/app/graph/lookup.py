"""Index lookups that stay complete when other workspaces share the index (task 7.5).

Neo4j's vector and full-text indexes return the global top-k, and the workspace filter can only
run after. So other workspaces' nearer nodes could use up all k and hide this one's matches.
`widened` asks again with a larger k until enough of this workspace's rows came back, or the
index has nothing left to give.
"""

from typing import Any

from neo4j import AsyncDriver, AsyncManagedTransaction

from app.config import THRESHOLDS, Thresholds
from app.graph import repo


async def widened(
    driver: AsyncDriver,
    query: str,
    ws: str,
    want: int,
    cfg: Thresholds = THRESHOLDS,
    **params: Any,
) -> list[Any]:
    """Run `query` (takes $k, returns a boolean `mine` per raw index hit) and keep our rows."""
    k = want
    while True:
        rows = await repo.execute(driver, query, ws, k=k, **params)
        mine = [r for r in rows if r["mine"]]
        # Fewer raw hits than asked means the index is exhausted: a bigger k changes nothing.
        if len(mine) >= want or len(rows) < k or k >= cfg.LOOKUP_K_MAX:
            return mine
        k = min(k * cfg.LOOKUP_K_GROWTH, cfg.LOOKUP_K_MAX)


async def widened_tx(
    tx: AsyncManagedTransaction,
    query: str,
    ws: str,
    want: int,
    cfg: Thresholds = THRESHOLDS,
    **params: Any,
) -> list[Any]:
    """The same inside an open transaction (entity resolution runs in one)."""
    k = want
    while True:
        rows = await (await repo.run(tx, query, ws, k=k, **params)).data()
        mine = [r for r in rows if r["mine"]]
        if len(mine) >= want or len(rows) < k or k >= cfg.LOOKUP_K_MAX:
            return mine
        k = min(k * cfg.LOOKUP_K_GROWTH, cfg.LOOKUP_K_MAX)
