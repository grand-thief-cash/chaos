"""Leto API for the persistent Hermes profile's native extensions."""
import asyncio
import json
import os
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, HTTPException
from pydantic import Field

from workbench import StrictModel


class ExtensionChange(StrictModel):
    action: Literal["install", "update", "enable", "disable", "create", "edit", "remove"]
    name: str = Field(min_length=1, max_length=220, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.+/-]*$")
    content: str = Field(default="", max_length=65_536)


def install_routes(app, workbench, authorize, authorize_configuration):
    guard = [Depends(authorize)]
    families = Literal["skills", "plugins"]
    operations: dict = {}
    script = Path(__file__).with_name("native_extensions.py").resolve()

    async def native(family, action, **parameters):
        profile = str(workbench.profile)
        env = {key: os.environ[key] for key in ("PATH", "LANG", "SSL_CERT_FILE", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")
               if key in os.environ}
        env.update(HERMES_HOME=profile, HOME=profile, PYTHONPATH="/opt/hermes", PYTHONDONTWRITEBYTECODE="1")
        process = await asyncio.create_subprocess_exec(
            workbench.executable, str(script), env=env, cwd=profile, start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            request = json.dumps({"family": family, "action": action, **parameters}).encode()
            output, _ = await asyncio.wait_for(process.communicate(request), timeout=95)
        except TimeoutError:
            await workbench.kill(process)
            raise HTTPException(504, "EXTENSION_TIMEOUT") from None
        if process.returncode:
            raise HTTPException(502, "NATIVE_EXTENSION_ERROR")
        try:
            result = json.loads(output)
        except ValueError:
            raise HTTPException(502, "NATIVE_EXTENSION_ERROR") from None
        if not result.get("ok"):
            raise HTTPException(422, str(result.get("error") or "EXTENSION_CHANGE_FAILED")[:2400])
        return result

    @app.get("/extensions/{family}", dependencies=guard)
    async def list_extensions(family: families, catalog: bool = False):
        return await native(family, "catalog" if catalog else "list")

    @app.get("/extensions/skills/content", dependencies=guard)
    async def skill_content(name: str):
        if len(name) > 220:
            raise HTTPException(422, "INVALID_EXTENSION_NAME")
        return await native("skills", "content", name=name)

    @app.get("/extension-operations/{operation_id}", dependencies=guard)
    async def extension_operation(operation_id: str):
        if operation_id not in operations:
            raise HTTPException(404, "OPERATION_NOT_FOUND")
        return operations[operation_id]

    async def apply(operation_id, family, payload):
        try:
            result = await native(family, payload.action, name=payload.name, content=payload.content)
            operations[operation_id].update(status="succeeded", result=result)
        except HTTPException as error:
            operations[operation_id].update(status="failed", error=error.detail)
        except (OSError, ValueError):
            operations[operation_id].update(status="failed", error="NATIVE_EXTENSION_ERROR")
        finally:
            workbench.editing_profile = False
            workbench.execution_gate.release()

    @app.post("/extensions/{family}", status_code=202, dependencies=[Depends(authorize_configuration)])
    async def change_extension(family: families, payload: ExtensionChange):
        if workbench.active or workbench.editing_profile:
            raise HTTPException(409, "AGENT_BUSY")
        if any(part in {"", ".", ".."} for part in payload.name.split("/")):
            raise HTTPException(422, "INVALID_EXTENSION_NAME")
        if not workbench.execution_gate.acquire(blocking=False):
            raise HTTPException(409, "AGENT_BUSY")
        workbench.editing_profile = True
        operation_id = uuid4().hex
        if len(operations) >= 50:
            del operations[next(iter(operations))]
        operations[operation_id] = {"id": operation_id, "status": "running"}
        asyncio.create_task(apply(operation_id, family, payload))
        return operations[operation_id]
