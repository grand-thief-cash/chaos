"""Invoke the registry and mutation paths used by the native Hermes dashboard."""
import contextlib
import io
import json
import os
from pathlib import Path
import site
import sys

site.addsitedir("/opt/hermes/.venv/lib/python3.14/site-packages")


def skill_inventory():
    from hermes_cli.config import load_config
    from hermes_cli.skills_config import get_disabled_skills
    from tools.skill_usage import _read_bundled_names, _read_hub_installed_names
    from tools.skills_tool import find_all_skills

    disabled = get_disabled_skills(load_config())
    bundled, hub = _read_bundled_names(), _read_hub_installed_names()
    return [
        {"name": item["name"], "description": item.get("description", ""),
         "category": item.get("category", ""), "enabled": item["name"] not in disabled,
         "source": "hub" if item["name"] in hub else "bundled" if item["name"] in bundled else "local"}
        for item in find_all_skills(skip_disabled=True)
    ]


def plugins_inventory():
    from hermes_cli.plugins_cmd import _discover_all_plugins, _get_disabled_set, _get_enabled_set, _plugin_status

    enabled, disabled = _get_enabled_set(), _get_disabled_set()
    return [{"name": name, "key": key, "version": version, "description": description,
             "source": source, "status": _plugin_status(name, enabled, disabled, key, source=source, dir_path=location)}
            for name, version, description, source, location, key in _discover_all_plugins()]


def skills_catalog():
    from tools.skills_hub import HubLockFile
    from tools.skills_hub_official import OptionalSkillSource

    installed = {value.get("identifier") for value in HubLockFile().list_installed()}
    names = {value["name"] for value in skill_inventory()}
    return [{"name": entry.name, "key": entry.identifier, "description": entry.description,
             "installed": entry.identifier in installed or entry.name in names}
            for entry in OptionalSkillSource().list_local()]


def plugins_catalog():
    from hermes_cli.plugins_cmd import _discover_all_plugins
    from hermes_cli.plugins_cmd_catalog import installed_catalog_state

    inventory = {row["key"]: row for row in plugins_inventory()}
    installed = {}
    for name, _, _, _, location, key in _discover_all_plugins():
        info = {"dir": str(location) if location else "", "runtime_status": inventory[key]["status"]}
        installed[name] = installed[key] = info
    return [{"name": row["name"], "key": row["name"], "title": row.get("title"),
             "description": row.get("description"), "version": row.get("version"),
             "installed": row.get("installed", False), "update_available": row.get("update_available", False)}
            for row in installed_catalog_state(installed)["entries"]]


def skill_action(payload):
    from hermes_cli.config import load_config
    from hermes_cli.skills_config import get_disabled_skills, save_disabled_skills
    from tools.skill_manager_tool import _create_skill, _delete_skill, _edit_skill, _find_skill

    action, name = payload["action"], payload["name"]
    if action == "install":
        if name not in {row["key"] for row in skills_catalog()}:
            return {"ok": False, "error": "Skill is not in the bundled official catalog."}
        from hermes_cli.skills_hub import _install_skill
        from rich.console import Console
        journal = io.StringIO()
        _, _, installed = _install_skill(name, "", False, Console(file=journal), True, True, "", "official")
        return {"ok": bool(installed), "error": journal.getvalue()[-2400:] if not installed else ""}
    found = _find_skill(name)
    if action == "content":
        if not found:
            return {"ok": False, "error": "Skill not found."}
        text = (found["path"] / "SKILL.md").read_text(encoding="utf-8-sig")
        return {"ok": True, "content": text[:65_536]}
    if action in {"enable", "disable"}:
        if not found:
            return {"ok": False, "error": "Skill not found."}
        config = load_config()
        disabled = get_disabled_skills(config)
        (disabled.discard if action == "enable" else disabled.add)(name)
        save_disabled_skills(config, disabled)
        return {"ok": True}
    if action == "create":
        result = _create_skill(name, payload["content"], None)
    elif action == "edit":
        result = _edit_skill(name, payload["content"])
    elif action == "remove":
        from tools.skill_usage import _read_bundled_names
        if name in _read_bundled_names():
            return {"ok": False, "error": "Bundled skills can be disabled."}
        from tools.skills_hub import HubLockFile
        from hermes_cli.skills_hub import do_uninstall
        if name in {entry["name"] for entry in HubLockFile().list_installed()}:
            do_uninstall(name, skip_confirm=True)
            return {"ok": _find_skill(name) is None}
        result = _delete_skill(name)
    else:
        return {"ok": False, "error": "Unknown skill operation."}
    return {"ok": bool(result.get("success")), "error": result.get("error", "")}


def plugin_action(payload):
    from hermes_cli.plugins_cmd import dashboard_set_agent_plugin_enabled
    from hermes_cli.plugins_cmd_install import dashboard_install_plugin
    from hermes_cli.plugins_cmd_remove import dashboard_remove_user_plugin
    from hermes_cli.plugins_cmd_update import dashboard_update_user_plugin

    action, name = payload["action"], payload["name"]
    if action == "install":
        return dashboard_install_plugin("", force=False, enable=False, catalog_name=name, assume_deps_consent=False)
    if action == "update":
        return dashboard_update_user_plugin(name)
    if action == "remove":
        return dashboard_remove_user_plugin(name)
    if action in {"enable", "disable"}:
        return dashboard_set_agent_plugin_enabled(name, enabled=action == "enable")
    return {"ok": False, "error": "Unknown plugin operation."}


def run(payload):
    from native_profile import prepare_native_profile
    prepare_native_profile(Path(os.environ["HERMES_HOME"]))
    from tools.skills_sync import sync_skills
    sync_skills(quiet=True)
    family, action = payload["family"], payload["action"]
    if action == "list":
        return {"ok": True, "entries": skill_inventory() if family == "skills" else plugins_inventory()}
    if action == "catalog":
        return {"ok": True, "entries": skills_catalog() if family == "skills" else plugins_catalog()}
    return skill_action(payload) if family == "skills" else plugin_action(payload)


if __name__ == "__main__":
    request = json.load(sys.stdin)
    # Keep native diagnostics out of the JSON protocol.
    with contextlib.redirect_stdout(sys.stderr):
        response = run(request)
    print(json.dumps(response, ensure_ascii=False, default=str))
