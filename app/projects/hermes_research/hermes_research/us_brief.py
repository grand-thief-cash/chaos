"""Rank follow-up questions without exposing source text or granting tools."""
import json
import sys
from time import monotonic
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

MODEL = "Qwen3.6-35B-A3B-UD-Q2_K_XL"
ENDPOINT = "http://192.168.31.170:8080/v1/chat/completions"
QUESTIONS = ("STALE", "INVALIDATED", "PARTICIPATION", "VOLATILITY", "TREND")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def qwen(payload):
    return complete(payload, (
            'Prioritize the most urgent research checks. Missing close or invalidation comes first. '
            'Return only JSON with exactly the same direction and all the same checks in priority '
            'order. Example: {"direction":"UNKNOWN","checks":["STALE","TREND"]}'), 150)


def complete(payload, system, tokens):
    body = dict(model=MODEL, temperature=0, max_tokens=tokens,
                chat_template_kwargs={"enable_thinking": False}, messages=[
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload)}])
    request = Request(ENDPOINT, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=25) as response:
        content = json.loads(response.read(32768))["choices"][0]["message"]["content"]
    return json.loads(content)


def rank(payload, ask=qwen):
    direction, checks = payload["direction"], payload["checks"]
    if (set(payload) != {"direction", "checks"} or direction not in ("UP", "DOWN", "TRANSITION", "UNKNOWN")
            or type(checks) is not list or not checks or not set(checks) <= set(QUESTIONS)
            or len(set(checks)) != len(checks)):
        raise ValueError("Unexpected evidence")
    expected = checks.copy()
    started = monotonic()
    status = "CONFLICT"
    try:
        result = ask(dict(direction=direction, checks=checks.copy()))
        order = result["checks"]
        urgent = [key for key in expected if key in ("STALE", "INVALIDATED")]
        if (result == dict(direction=direction, checks=order) and type(order) is list
                and sorted(order) == sorted(expected) and order[:len(urgent)] == urgent):
            status, expected = "VERIFIED", order
    except (OSError, TimeoutError):
        status = "UNAVAILABLE"
    except (ValueError, TypeError, KeyError, IndexError):
        status = "CONFLICT"
    return dict(checks=expected, direction=direction, status=status, model=MODEL,
                elapsed_ms=round(1000*(monotonic()-started)))


if __name__ == "__main__":
    print(json.dumps(rank(json.loads(sys.stdin.read(1024)))))
