"""Run a native Hermes turn and emit structured browser events."""
from contextvars import ContextVar
import json
import os
from pathlib import Path
import site
import sys
import time
from urllib.parse import urlsplit

site.addsitedir("/opt/hermes/.venv/lib/python3.14/site-packages")

from hermes_cli.stream_json import StreamJsonEmitter
from hermes_constants import parse_reasoning_effort


from telemetry import describe_tool, prompt_estimates


class WorkbenchEmitter(StreamJsonEmitter):
    def __init__(self, model, session_id, credential):
        self.credential = credential
        self.tool_context = ContextVar("workbench_tool_context", default=None)
        self.pending_arguments = {}
        super().__init__(model, session_id)

    def on_tool_progress(self, event_type, tool_name=None, preview=None, args=None, **kwargs):
        name = tool_name or "unknown"
        call_id = kwargs.get("tool_call_id") or name
        if event_type == "tool.started":
            self.pending_arguments[call_id] = args
        elif event_type == "tool.completed":
            args = self.pending_arguments.pop(call_id, args)
        server = None
        if name.startswith("mcp_"):
            from tools import mcp_tool
            server = getattr(mcp_tool, "_mcp_tool_server_names", {}).get(name)
        details = describe_tool(name, args, kwargs.get("result"), self.credential, mcp_server=server)
        if event_type == "tool.completed":
            for field in ("query", "urls", "command", "command_hidden", "working_dir"):
                details.pop(field, None)
        token = self.tool_context.set(details)
        try:
            # Preserve the native stream-json envelope and researcher tool evidence.
            super().on_tool_progress(event_type, tool_name, preview, args, **kwargs)
        finally:
            self.tool_context.reset(token)

    def _emit(self, event):
        if event.get("type") in {"tool_use", "tool_result"} and (details := self.tool_context.get()):
            event = {**event, "details": details}
        super()._emit(event)


def configured_extra_body(base_url, thinking):
    if thinking not in {"on", "off"}:
        return {}
    if urlsplit(base_url).hostname == "openrouter.ai":
        return {"reasoning": {"enabled": thinking == "on"}}
    return {"chat_template_kwargs": {"enable_thinking": thinking == "on"}}


def apply_profile_config(home, turn):
    from hermes_cli.config import fast_safe_load

    path = home / "config.yaml"
    previous = fast_safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    profile = {**(previous or {}), **turn}
    profile.pop("workbench", None)
    temporary = home / ".turn-profile.tmp"
    temporary.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)
    return profile


def persist_history(dest, messages):
    encoded = json.dumps(messages, ensure_ascii=False).encode()
    if len(encoded) > 8 * 1024 * 1024:
        return False
    temporary = dest.with_suffix(".pending")
    temporary.write_bytes(encoded)
    temporary.chmod(0o600)
    temporary.replace(dest)
    return True


def count(value):
    return value if type(value) is int and value >= 0 else None


def field(value, name):
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def main() -> int:
    warmed = sys.argv[1:] == ["--warm"]
    if warmed:
        from run_agent import AIAgent
        raw = sys.stdin.readline()
        if not raw:
            return 0
        job = json.loads(raw)
        sys.argv[1:] = job["arguments"]
        os.chdir(job["cwd"])
        os.environ.update(OPENAI_API_KEY=job["api_key"], OPENAI_BASE_URL=job["base_url"])

    home = Path(os.environ["HERMES_HOME"])
    session_history = Path(sys.argv[4]) if len(sys.argv) > 4 else None
    shared_profile = len(sys.argv) > 3
    config_source = Path(sys.argv[3]) if shared_profile else home / "config.yaml"
    config = json.loads(config_source.read_text(encoding="utf-8"))
    model = config["model"]
    options = config.get("workbench", {})
    session_id = options.get("session_id") or (session_history.parent.name if session_history else "")
    api_key = os.environ.get("OPENAI_API_KEY")
    emitter = WorkbenchEmitter(model["default"], session_id, api_key if api_key != "local" else None)
    emitter._emit({"type": "phase", "phase": "setup"})
    toolsets = list(config["toolsets"])
    history = None
    if shared_profile:
        from native_profile import prepare_native_profile
        prepare_native_profile(home)
        shared_config = {key: config[key] for key in ("_config_version", "model", "toolsets", "web", "memory", "approvals",
                                                           "terminal", "command_allowlist")
                         if key in config}
        profile = apply_profile_config(home, shared_config)
        if "terminal" in toolsets:
            from task_terminal import configure_terminal
            references = options.get("terminal_references")
            configure_terminal(Path.cwd(), Path(references) if references else None)
        from tools.skills_sync import sync_skills
        from hermes_cli.plugins import discover_plugins, get_plugin_toolsets
        sync_skills(quiet=True)
        discover_plugins()
        toolsets = list(dict.fromkeys(["skills", *toolsets, *(item[0] for item in get_plugin_toolsets())]))
        if profile.get("mcp_servers"):
            from tools.mcp_tool_discovery import discover_mcp_tools
            from tools.registry import registry
            emitter._emit({"type": "phase", "phase": "mcp_discovery"})
            discovered = discover_mcp_tools()
            toolsets = list(dict.fromkeys([*toolsets, *(toolset for name in discovered
                                                       if (toolset := registry.get_toolset_for_tool(name)))]))
        if session_history and session_history.exists():
            history = json.loads(session_history.read_text(encoding="utf-8"))

    if project_socket := options.get("project_socket"):
        from project_exec import register_tool
        toolsets.append(register_tool(project_socket))

    from run_agent import AIAgent

    emitter._emit({"type": "phase", "phase": "agent_init"})
    reasoning = parse_reasoning_effort(sys.argv[2]) if sys.argv[2] != "default" else None
    overrides = {}
    if extra := configured_extra_body(model["base_url"], options.get("thinking")):
        overrides["extra_body"] = extra
    if options.get("temperature") is not None:
        overrides["temperature"] = options["temperature"]

    reasoning_observed = False

    def observed_reasoning(value):
        nonlocal reasoning_observed
        if value and not reasoning_observed:
            reasoning_observed = True
            emitter._emit({"type": "thinking"})

    class MeasuredAgent(AIAgent):
        def call_with_metrics(self, call, args, kwargs, streaming):
            begin = time.monotonic()
            request = kwargs.get("api_kwargs", args[0] if args else {})
            measurement = {"type": "phase", "phase": "model_request", "streaming": streaming}
            if isinstance(request, dict):
                try:
                    measurement["breakdown"] = prompt_estimates(request)
                except (AttributeError, TypeError, ValueError):
                    pass
            emitter._emit(measurement)
            try:
                response = call(*args, **kwargs)
            except BaseException:
                emitter._emit({"type": "phase", "phase": "model_error",
                               "duration_ms": round((time.monotonic() - begin) * 1000)})
                raise
            usage = field(response, "usage")
            prompt = count(field(usage, "prompt_tokens"))
            completion = count(field(usage, "completion_tokens"))
            details = field(usage, "completion_tokens_details")
            cached = field(usage, "prompt_tokens_details")
            emitter._emit({"type": "phase", "phase": "model_returned",
                           "duration_ms": round((time.monotonic() - begin) * 1000),
                           "usage": {"input": prompt, "output": completion,
                                     "reasoning": count(field(details, "reasoning_tokens")),
                                     "cache_read": count(field(cached, "cached_tokens"))}})
            return response

        def _compress_context(self, messages, *args, **kwargs):
            begin = time.monotonic()
            emitter._emit({"type": "phase", "phase": "compression_started"})
            try:
                from agent.model_metadata import estimate_messages_tokens_rough
                before = estimate_messages_tokens_rough(messages)
                result = super()._compress_context(messages, *args, **kwargs)
                after = estimate_messages_tokens_rough(result[0]) if result and isinstance(result[0], list) else before
                emitter._emit({"type": "phase", "phase": "compression_finished",
                               "duration_ms": round((time.monotonic() - begin) * 1000),
                               "compression": {"before": before, "after": after}})
                return result
            except Exception:
                emitter._emit({"type": "phase", "phase": "compression_error"})
                raise

        def _interruptible_streaming_api_call(self, *args, **kwargs):
            return self.call_with_metrics(super()._interruptible_streaming_api_call, args, kwargs, True)

        def _interruptible_api_call(self, *args, **kwargs):
            return self.call_with_metrics(super()._interruptible_api_call, args, kwargs, False)

    agent = MeasuredAgent(
        model=model["default"], provider=model.get("provider", "custom"), base_url=model["base_url"],
        api_key=os.environ["OPENAI_API_KEY"], api_mode="chat_completions",
        max_iterations=config["agent"]["max_turns"], enabled_toolsets=toolsets,
        ephemeral_system_prompt=options.get("system_prompt") or None,
        max_tokens=options.get("max_output_tokens"), reasoning_config=reasoning,
        reasoning_callback=observed_reasoning, request_overrides=overrides,
        quiet_mode=True, platform="cli", cwd=os.getcwd(),
        session_id=session_id or None,
        skip_context_files=True, skip_memory=True, skip_background_review=True,
    )
    emitter.attach(agent)
    agent.suppress_status_output = True
    prompt = Path(sys.argv[1]).read_text(encoding="utf-8")
    window = count(getattr(agent.context_compressor, "context_length", None))
    emitter._emit({"type": "phase", "phase": "preflight", "context_limit": window})
    result = agent.run_conversation(prompt, conversation_history=history)
    emitter._emit({"type": "phase", "phase": "saving"})
    incomplete = bool(result.get("failed") or result.get("partial") or result.get("error") or result.get("completed") is False)
    if session_history and (not incomplete or options.get("persist_partial")):
        messages = result.get("messages")
        if messages and not persist_history(session_history, messages):
            result["error"] = "Conversation history exceeded the storage limit."
            incomplete = True
    counts = {name: count(result.get(field)) for name, field in (
        ("input", "input_tokens"), ("output", "output_tokens"), ("reasoning", "reasoning_tokens"),
        ("cache_read", "cache_read_tokens"), ("cache_write", "cache_write_tokens"),
    )}
    # Hermes uses mutually exclusive canonical usage buckets for input and cache.
    if counts["input"] is not None:
        counts["input"] += (counts["cache_read"] or 0) + (counts["cache_write"] or 0)
    emitter._emit({"type": "usage", "tokens": counts})
    return emitter.emit_result(result, session_id=agent.session_id, exit_code=int(incomplete))


if __name__ == "__main__":
    sys.exit(main())
