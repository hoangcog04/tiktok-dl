from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from cli.main import run_topic_crawls
from config import ConfigLoader
from core import TopicSpec
from server.jobs import JobManager


class TopicCrawlRequest(BaseModel):
    topic: str = Field(min_length=1)
    queries: List[str] = Field(default_factory=list)
    hashtags: List[str] = Field(default_factory=list)
    limit: Optional[int] = Field(default=None, ge=1, le=1000)
    days: Optional[int] = Field(default=None, ge=0, le=365)
    candidate_limit: Optional[int] = Field(default=None, ge=1)
    region: Optional[str] = None
    language: Optional[str] = None


class JobResponse(BaseModel):
    job_id: str
    status: str
    topic: str


def build_app(config: ConfigLoader) -> FastAPI:
    async def executor(payload_json: str) -> Dict[str, int]:
        payload = json.loads(payload_json)
        topic = TopicSpec(
            name=payload["topic"],
            queries=payload.get("queries") or [],
            hashtags=payload.get("hashtags") or [],
        )
        results = await run_topic_crawls(
            config,
            [topic],
            limit=payload.get("limit"),
            days=payload.get("days"),
            candidate_limit=payload.get("candidate_limit"),
            region=payload.get("region"),
            language=payload.get("language"),
        )
        result = results[0]
        return {
            "total": result.selected_count,
            "success": result.success,
            "failed": result.failed,
            "skipped": result.skipped,
        }

    server_cfg = config.get("server") or {}
    manager = JobManager(
        executor=executor,
        max_concurrency=int(server_cfg.get("max_concurrent_jobs") or 3),
        max_jobs=int(server_cfg.get("max_jobs") or JobManager.DEFAULT_MAX_JOBS),
        job_ttl_seconds=float(
            server_cfg.get("job_ttl_seconds") or JobManager.DEFAULT_JOB_TTL_SECONDS
        ),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await manager.shutdown()

    app = FastAPI(
        title="TikTok Topic Crawler API",
        version="1.0.0",
        description="Discover, rank and download TikTok videos by topic.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.job_manager = manager

    @app.get("/api/v1/health")
    async def health() -> Dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/crawl-topic", response_model=JobResponse)
    async def create_job(req: TopicCrawlRequest) -> JobResponse:
        payload = req.model_dump()
        if payload.get("candidate_limit") and payload.get("limit"):
            if payload["candidate_limit"] < payload["limit"]:
                raise HTTPException(
                    status_code=422,
                    detail="candidate_limit must be >= limit",
                )
        job = await manager.submit(json.dumps(payload, ensure_ascii=False))
        return JobResponse(job_id=job.job_id, status=job.status, topic=req.topic)

    @app.get("/api/v1/jobs/{job_id}")
    async def get_job(job_id: str) -> Dict[str, Any]:
        job = await manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        data = job.to_dict()
        try:
            data["topic"] = json.loads(data.pop("url"))["topic"]
        except Exception:
            data["topic"] = data.pop("url", "")
        return data

    @app.get("/api/v1/jobs")
    async def list_jobs() -> Dict[str, Any]:
        jobs = []
        for job in await manager.list_jobs():
            data = job.to_dict()
            try:
                data["topic"] = json.loads(data.pop("url"))["topic"]
            except Exception:
                data["topic"] = data.pop("url", "")
            jobs.append(data)
        capacity = await manager.capacity()
        return {
            **capacity,
            "jobs": jobs,
        }

    return app


async def run_server(config: ConfigLoader, *, host: str, port: int) -> None:
    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(build_app(config), host=host, port=port, log_level="info")
    )
    await server.serve()
