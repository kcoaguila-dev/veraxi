import asyncio
import hmac
import os
import signal
import sys
import tempfile
from collections.abc import Callable

from backend.storage.errors import SERVICE_BOUNDARY_ERRORS
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI()

MAX_OUTPUT_BYTES = 65_536
MAX_DRAIN_BYTES = 1_048_576
_CHUNK_SIZE = 8_192
_TRUNCATED_SUFFIX = "\n...[output truncated]"


class CodeExecutionRequest(BaseModel):
    code: str = Field(max_length=100_000)
    timeout: int = Field(default=10, ge=1, le=30)


class CodeExecutionResponse(BaseModel):
    stdout: str
    stderr: str
    exit_code: int


def _verify_authorization(authorization: str | None) -> None:
    """Enforce fail-closed Bearer secret authentication on /execute."""
    expected_secret = os.environ.get("CODE_INTERPRETER_SECRET", "").strip()
    if not expected_secret:
        allow_unauth = (
            os.environ.get("CODE_INTERPRETER_ALLOW_UNAUTHENTICATED", "false").lower()
            == "true"
        )
        if allow_unauth:
            return
        raise HTTPException(
            status_code=503,
            detail="Code interpreter secret is not configured.",
        )

    token = (
        authorization[7:]
        if authorization and authorization.startswith("Bearer ")
        else ""
    )
    if not hmac.compare_digest(token, expected_secret):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _kill_process_group(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None or not proc.pid:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except ProcessLookupError:
        pass


async def _read_stream_bounded(
    stream: asyncio.StreamReader | None,
    *,
    max_bytes: int = MAX_OUTPUT_BYTES,
    max_drain: int = MAX_DRAIN_BYTES,
    on_flood: Callable[[], None] | None = None,
) -> tuple[bytes, bool]:
    """Read an async stream incrementally without buffering unbounded RAM."""
    if stream is None:
        return b"", False

    buf = bytearray()
    truncated = False
    discarded = 0

    while True:
        chunk = await stream.read(_CHUNK_SIZE)
        if not chunk:
            break
        remaining = max_bytes - len(buf)
        if remaining > 0:
            buf.extend(chunk[:remaining])
            overflow = len(chunk) - remaining
            if overflow > 0:
                truncated = True
                discarded += overflow
        else:
            truncated = True
            discarded += len(chunk)

        if discarded >= max_drain:
            if on_flood is not None:
                on_flood()
            break

    return bytes(buf), truncated


def _decode_output(raw: bytes, truncated: bool) -> str:
    text = raw.decode("utf-8", errors="replace")
    return f"{text}{_TRUNCATED_SUFFIX}" if truncated else text


@app.post("/execute", response_model=CodeExecutionResponse)
async def execute_code(
    req: CodeExecutionRequest,
    authorization: str | None = Header(default=None),
):
    # Security: This runs as whatever user the container runs as.
    # In a real production setup with LibreChat, they use NsJail or libkrun.
    # For this implementation, we rely on the Docker container isolation.
    _verify_authorization(authorization)

    temp_path: str | None = None
    proc: asyncio.subprocess.Process | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
            f.write(req.code)
            temp_path = f.name

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            temp_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        def kill_pg() -> None:
            _kill_process_group(proc)
        try:
            (stdout_b, stdout_trunc), (stderr_b, stderr_trunc), _ = (
                await asyncio.wait_for(
                    asyncio.gather(
                        _read_stream_bounded(proc.stdout, on_flood=kill_pg),
                        _read_stream_bounded(proc.stderr, on_flood=kill_pg),
                        proc.wait(),
                    ),
                    timeout=req.timeout,
                )
            )
        except TimeoutError:
            _kill_process_group(proc)
            await proc.wait()
            return CodeExecutionResponse(
                stdout="",
                stderr=f"Execution timed out after {req.timeout} seconds.",
                exit_code=-1,
            )

        return CodeExecutionResponse(
            stdout=_decode_output(stdout_b, stdout_trunc),
            stderr=_decode_output(stderr_b, stderr_trunc),
            exit_code=proc.returncode or 0,
        )
    except HTTPException:
        raise
    except SERVICE_BOUNDARY_ERRORS as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if temp_path is not None and await asyncio.to_thread(os.path.exists, temp_path):
            await asyncio.to_thread(os.remove, temp_path)
