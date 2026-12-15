"""Test-only proxy that substitutes one failure after each successful mutation."""

import os

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

app: FastAPI = FastAPI()
attempts: dict[str, int] = {}


@app.api_route(path="/{path:path}", methods=["GET", "POST"])
async def forward(path: str, request: Request) -> Response:
    """Forward requests, then hide the first committed mutation behind a 503."""
    if path == "_faults":
        return JSONResponse(content=attempts)
    operation_id: str | None = request.headers.get("idempotency-key")
    async with httpx.AsyncClient(base_url=os.environ["SESSION_SERVICE_URL"]) as client:
        result: httpx.Response = await client.request(
            method=request.method,
            url=f"/{path}",
            params=request.query_params,
            content=await request.body(),
            headers={
                "content-type": request.headers.get("content-type", "application/json"),
                **({"Idempotency-Key": operation_id} if operation_id else {}),
            },
        )
    if request.method == "POST" and operation_id:
        attempts[operation_id] = attempts.get(operation_id, 0) + 1
        if result.is_success and attempts[operation_id] == 1:
            return JSONResponse(
                content={"detail": "injected post-commit response failure"}, status_code=503
            )
    return Response(
        content=result.content,
        status_code=result.status_code,
        media_type=result.headers.get("content-type", "application/json"),
    )
