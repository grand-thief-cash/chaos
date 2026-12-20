"""Hermes Agent process. Only validated enums enter the model, no workspace or tool access."""
import contextlib
import json
import site
import sys

MODEL = "Qwen3.6-35B-A3B-UD-Q2_K_XL"


ENDPOINT = "http://192.168.31.170:8080/v1"


def run(payload):
    import os
    endpoint = os.environ.get("US_LOCAL_ENDPOINT", ENDPOINT)
    if endpoint != ENDPOINT:
        raise ValueError("Unapproved local research connection")
    sys.path.insert(0, "/opt/hermes")
    site.addsitedir("/opt/hermes/.venv/lib/python3.14/site-packages")
    from run_agent import AIAgent

    agent = AIAgent(provider="custom", api_key="local", base_url=endpoint,
                    model=MODEL, api_mode="chat_completions", enabled_toolsets=[],
                    max_iterations=2, max_tokens=720, reasoning_config={"enabled": False},
                    request_overrides={"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}},
                    skip_memory=True, skip_context_files=True, skip_background_review=True,
                    quiet_mode=True, run_budget_seconds=55)
    if agent.tools:
        raise RuntimeError("Research must be tool-free")
    answer = agent.run_conversation(user_message=payload)
    if not answer.get("completed") or answer.get("failed") or answer.get("partial"):
        raise RuntimeError("Incomplete agent response")
    return dict(decisions=json.loads(answer["final_response"]), session=answer["session_id"],
                model=MODEL, calls=answer["api_calls"], tokens=answer["total_tokens"])


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        response = run(sys.stdin.read(8192))
    print(json.dumps(response))
