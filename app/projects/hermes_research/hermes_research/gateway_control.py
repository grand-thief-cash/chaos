"""Use Hermes' own control RPC; a detached CLI is not proof its agent stopped."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
import time


def settled(snapshot):
    return snapshot.get("running") is False and not snapshot.get("pending") and not snapshot.get("prompts")


async def stop_and_wait(client, session_id, timeout=25, poll_seconds=.25):
    deadline = time.monotonic() + timeout
    snapshot = await client.rpc("session.resume", session_id=session_id, omit_messages=True, _timeout=5)
    if settled(snapshot):
        return {"settled": True, "interrupted": False, "session_id": session_id, "reason": "already_idle"}
    generation = snapshot.get("execution_generation")
    if not isinstance(generation, int):
        return {"settled": False, "session_id": session_id, "reason": "missing_execution_generation"}
    await client.rpc("session.interrupt", session_id=session_id, execution_generation=generation, _timeout=5)
    while time.monotonic() < deadline:
        snapshot = await client.rpc("session.resume", session_id=session_id, omit_messages=True, _timeout=5)
        if settled(snapshot):
            return {"settled": True, "interrupted": True, "session_id": session_id, "execution_generation": snapshot.get("execution_generation")}
        if any(row.get("status") == "unknown" for row in snapshot.get("pending", [])):
            return {"settled": False, "session_id": session_id, "reason": "unknown_admission_requires_attention"}
        await asyncio.sleep(poll_seconds)
    return {"settled": False, "session_id": session_id, "reason": "gateway_did_not_settle_before_deadline"}


async def control(session_id, timeout):
    from hermes_constants import get_hermes_home
    from hermes_cli.gateway_runtime import discover_gateway_endpoint, gateway_profile_home
    from hermes_cli.gateway_client import connect_gateway
    discovery = await asyncio.to_thread(discover_gateway_endpoint, gateway_profile_home(get_hermes_home()), timeout=2)
    if discovery.endpoint is None:
        return {"settled": False, "session_id": session_id, "reason": "no_existing_gateway_endpoint", "gateway_state": discovery.state}
    async with connect_gateway(endpoint=discovery.endpoint) as client:
        return await stop_and_wait(client, session_id, timeout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--source-root", required=True)
    parser.add_argument("--timeout", type=float, default=25)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(args.source_root).resolve()))
    try:
        result = asyncio.run(asyncio.wait_for(control(args.session_id, args.timeout), timeout=args.timeout + 2))
    except Exception as exc:
        result = {"settled": False, "session_id": args.session_id, "reason": "gateway_control_" + type(exc).__name__}
    print(json.dumps(result))
    return 0 if result.get("settled") else 1


if __name__ == "__main__":
    raise SystemExit(main())
