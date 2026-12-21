import asyncio
import hmac
import os
import signal
import tempfile

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI()


class CodeExecutionRequest(BaseModel):
    code: str = Field(max_length=100_000)
    timeout: int = Field(default=10, ge=1, le=30)


class CodeExecutionResponse(BaseModel):
    stdout: str
    stderr: str
    exit_code: int


@app.post("/execute", response_model=CodeExecutionResponse)
async def execute_code(
    req: CodeExecutionRequest,
    authorization: str | None = Header(default=None),
):
    # Security: This runs as whatever user the container runs as.
    # In a real production setup with LibreChat, they use NsJail or libkrun.
    # For this implementation, we rely on the Docker container isolation.
    expected_secret = os.environ.get("CODE_INTERPRETER_SECRET", "")
    if expected_secret:
        token = (
            authorization[7:]
            if authorization and authorization.startswith("Bearer ")
            else ""
        )
        if not hmac.compare_digest(token, expected_secret):
            raise HTTPException(status_code=401, detail="Unauthorized")

    temp_path: str | None = None
    proc: asyncio.subprocess.Process | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
            f.write(req.code)
            temp_path = f.name

        proc = await asyncio.create_subprocess_exec(
            "python",
            temp_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=req.timeout
            )
        except TimeoutError:
            if proc.pid:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            return CodeExecutionResponse(
                stdout="",
                stderr=f"Execution timed out after {req.timeout} seconds.",
                exit_code=-1,
            )

        max_out = 65_536
        return CodeExecutionResponse(
            stdout=stdout_b[:max_out].decode("utf-8", errors="replace"),
            stderr=stderr_b[:max_out].decode("utf-8", errors="replace"),
            exit_code=proc.returncode or 0,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)
