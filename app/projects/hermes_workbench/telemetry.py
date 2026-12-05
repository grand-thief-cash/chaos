"""Browser-safe facts derived from native Hermes tool and model events."""
import json
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit

SENSITIVE_COMMAND = re.compile(
    r"api.?key|password|passwd|secret|authorization|credential|bearer|token|://[^/\s]+@"
    r"|(?:^|\s)(?:-p|-pw|--user|-u|-H|--header)(?:\s|=)", re.IGNORECASE
)
_SECRET_VALUE = re.compile(
    r"(?i)(?:authorization\s*[:=]|bearer\s+\S|(?:api.?key|pass(?:word|wd)?|secret|credential|token)\s*[:=]\s*\S)"
    r"|(?:\b(?:sk|ghp|gho|xoxb)-[A-Za-z0-9_-]{12,})"
)
_URL_SECRET = re.compile(r"(?:^|[_-])(?:key|token|secret|pass(?:word|wd)?|credential|auth|sig(?:nature)?)(?:$|[_-])|^x-amz-", re.I)


def safe_text(value, api_key, limit=600):
    if not isinstance(value, str):
        return None
    if api_key:
        value = value.replace(api_key, "[已隐藏]")
    return "\n".join("[已隐藏敏感内容]" if _SECRET_VALUE.search(line) else line
                     for line in value[:limit].splitlines()) or None


def safe_url(value, api_key):
    if not isinstance(value, str) or not 0 < len(value) <= 2000 or any(ch.isspace() for ch in value):
        return None
    if api_key and api_key in value:
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
            return None
        if any(_URL_SECRET.search(key) for key, _ in parse_qsl(parts.query, max_num_fields=100)):
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        return value
    except ValueError:
        return None


def result_object(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
    return {}


def describe_tool(name, args, raw_result, api_key, *, mcp_server=None):
    args = args if isinstance(args, dict) else {}
    result = result_object(raw_result)
    details = {}

    if name in {"skill_view", "skill_manage"}:
        details.update(skill=safe_text(result.get("name") or args.get("name"), api_key),
                       skill_file=safe_text(args.get("file_path"), api_key),
                       action=safe_text(args.get("action"), api_key))
    elif name in {"web_search", "web_extract"}:
        if name == "web_search":
            details["query"] = safe_text(args.get("query"), api_key, 800)
            data = result.get("data")
            rows = data.get("web") if isinstance(data, dict) else None
        else:
            urls = args.get("urls")
            if isinstance(urls, list):
                details["urls"] = [url for value in urls[:6] if (url := safe_url(value, api_key))]
            rows = result.get("results")
        if isinstance(rows, list):
            sources = []
            for row in rows[:8]:
                if not isinstance(row, dict):
                    continue
                meta = row.get("metadata")
                url = safe_url(row.get("url") or (meta.get("sourceURL") if isinstance(meta, dict) else None), api_key)
                if url:
                    sources.append({"url": url, "title": safe_text(row.get("title"), api_key, 300),
                                    "error": safe_text(row.get("error"), api_key, 240)})
            details["sources"] = sources
    elif name in {"terminal", "windows_project_exec"}:
        command = args.get("command")
        if isinstance(command, str) and command:
            if SENSITIVE_COMMAND.search(command) or (api_key and api_key in command):
                details["command_hidden"] = True
            else:
                details["command"] = command[:2400] + ("…" if len(command) > 2400 else "")
            details["working_dir"] = safe_text(args.get("workdir") or args.get("cwd"), api_key, 500)
        if type(result.get("exit_code")) is int:
            details["exit_code"] = result["exit_code"]
        if raw_result is not None:
            output = result.get("output")
            if not isinstance(output, str) and not result and isinstance(raw_result, str) and not raw_result.lstrip().startswith("{"):
                output = raw_result
            if isinstance(output, str) and not details.get("command_hidden"):
                details["output"] = safe_text(output, api_key, 4000)
                if details["output"] is not None and len(output) > 4000:
                    details["output"] += "\n…"
            if name == "windows_project_exec" and not details.get("command_hidden"):
                stderr = safe_text(result.get("stderr"), api_key, 980)
                error = safe_text(result.get("error"), api_key, 800)
                details["error"] = "\n".join(message for message in (error, stderr) if message) or None
            else:
                details["error"] = safe_text(result.get("error"), api_key, 1000)
    elif isinstance(name, str) and name.startswith("mcp_"):
        details.update(mcp=True, server=safe_text(mcp_server, api_key, 200))

    return {key: value for key, value in details.items() if value is not None and value != []}


def tool_observation(event, api_key):
    name = safe_text(event.get("name"), api_key, 160)
    if not name:
        return {}
    # Native result events carry sanitized fields built before Hermes truncates the raw tool result.
    details = event.get("details")
    if not isinstance(details, dict):
        details = describe_tool(name, event.get("input"), event.get("output"), api_key)
    return {"name": name, "call_id": safe_text(event.get("tool_call_id"), api_key, 160), **details}


def prompt_estimates(payload):
    """Approximate the request as sent, with each part attributed to one group."""
    from agent.model_metadata import estimate_tokens_rough

    def estimate(value):
        return estimate_tokens_rough(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str))

    groups = {}
    messages = payload.get("messages") or []
    user = next((index for index in range(len(messages) - 1, -1, -1)
                 if isinstance(messages[index], dict) and messages[index].get("role") == "user"), -1)
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        content = message.get("content")
        category = "tool_results" if role == "tool" else "current_user" if index == user else "history"
        if role in {"system", "developer"}:
            category = "system"
            if isinstance(content, str):
                sections = re.findall(r"<available_skills>.*?</available_skills>", content, re.DOTALL)
                for section in sections:
                    groups["skill_index"] = groups.get("skill_index", 0) + estimate(section)
                    content = content.replace(section, "", 1)
            message = {**message, "content": content}
        groups[category] = groups.get(category, 0) + estimate(message)
    for tool in payload.get("tools") or []:
        if isinstance(tool, dict):
            function = tool.get("function")
            name = str(function.get("name") or "") if isinstance(function, dict) else ""
            category = "mcp_schemas" if name.startswith("mcp_") else "tool_schemas"
            groups[category] = groups.get(category, 0) + estimate(tool)
    return groups
