"""Cluster routes: the user's jobs and the cluster's state, asked live from each ssh source's host
(see `tracker.cluster`). Sync `def` routes, so FastAPI runs them in its threadpool and a slow ssh
call holds up no other route."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Request

from tracker.api import deps
from tracker.cluster import ClusterCache, cluster_sources

router = APIRouter(prefix="/api/cluster")


def _cache(request: Request) -> ClusterCache:
    return request.app.state.cluster


@router.get("")
def get_cluster(request: Request, fresh: bool = False) -> list[dict]:
    """Per cluster source: `{source, fetched_at, error, status}`; `fetched_at` (unix seconds) is the
    time of `status`, the last good answer; `error` is set when the last attempt failed. `fresh`
    (the Refresh button) asks the host again unless the answer is only seconds old."""
    return [asdict(_cache(request).queue(src, fresh=fresh)) for src in cluster_sources(deps.settings(request))]


@router.get("/share")
def get_cluster_share(request: Request) -> list[dict]:
    """Per cluster source: `{source, fetched_at, error, text}`, the share's description."""
    return [asdict(_cache(request).share(src)) for src in cluster_sources(deps.settings(request))]
