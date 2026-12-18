#!/usr/bin/env python3
# ==============================================================================
# OpenStack Zsh Plugin Helper Script (op-helper.py)
# Author: Pawel Owczarczyk
# Repository: https://github.com/whoami96/openstack-zsh-plugin
# ==============================================================================

import json
import os
import sys

import yaml

XDG_CACHE_HOME = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
CACHE_DIR = os.path.join(XDG_CACHE_HOME, "openstack-zsh-plugin")
CACHE_FILE = os.path.join(CACHE_DIR, "clouds_cache.json")

def _find(env_var, name):
    """Resolves an openstacksdk config file: env var, then ./, ~/.config/openstack/, /etc/openstack/."""
    env_path = os.environ.get(env_var)
    if env_path and os.path.isfile(env_path):
        return os.path.abspath(env_path)
    for d in (".", os.path.expanduser("~/.config/openstack"), "/etc/openstack"):
        path = os.path.join(d, name)
        if os.path.isfile(path):
            return os.path.abspath(path)
    return None


def get_config_paths():
    """clouds.yaml plus secure.yaml, the two files openstacksdk merges (secure.yaml wins)."""
    return [
        p
        for p in (
            _find("OS_CLIENT_CONFIG_FILE", "clouds.yaml"),
            _find("OS_CLIENT_SECURE_FILE", "secure.yaml"),
        )
        if p
    ]


def _merge(base, over):
    """Deep merge like openstacksdk: a same-name cloud in secure.yaml overrides field by field."""
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


_SAFE_CLOUD_FIELDS = ("auth_type", "region_name", "identity_api_version", "interface")
_SAFE_AUTH_FIELDS = (
    "auth_url",
    "project_name",
    "project_domain_name",
    "username",
    "application_credential_id",
)


def _sanitize_clouds(raw_clouds):
    """Keeps only non-sensitive display fields so secrets never reach the cache."""
    if not isinstance(raw_clouds, dict):
        return {}

    sanitized = {}
    for name, cfg in raw_clouds.items():
        if not isinstance(cfg, dict):
            sanitized[str(name)] = {"auth": {}}
            continue

        entry = {k: cfg[k] for k in _SAFE_CLOUD_FIELDS if cfg.get(k) is not None}
        raw_auth = cfg.get("auth")
        if isinstance(raw_auth, dict):
            entry["auth"] = {
                k: raw_auth[k] for k in _SAFE_AUTH_FIELDS if raw_auth.get(k) is not None
            }
        else:
            entry["auth"] = {}
        sanitized[str(name)] = entry
    return sanitized

def _read_cache(path, mtime):
    """Returns cached clouds dict if the cache matches the source files' paths+mtimes."""
    try:
        with open(CACHE_FILE) as f:
            cache = json.load(f)
        if cache.get("source") == path and cache.get("mtime") == mtime:
            clouds = cache.get("clouds")
            if isinstance(clouds, dict):
                return clouds
    except (OSError, ValueError):
        # Corrupt/missing cache is just a cache miss, not a real error —
        # load_clouds() falls back to re-reading and rewriting it below.
        pass  # noqa: S110
    return None


def _write_cache(path, mtime, clouds):
    """Writes the sanitized cache with owner-only permissions."""
    try:
        os.makedirs(CACHE_DIR, mode=0o700, exist_ok=True)
        fd = os.open(CACHE_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"source": path, "mtime": mtime, "clouds": clouds}, f)
    except (OSError, TypeError):
        # Best-effort cache write; a failure here (e.g. read-only fs, or a
        # non-JSON-serializable YAML value like a date) shouldn't break
        # cloud lookups, which don't depend on the cache existing.
        pass  # noqa: S110


def load_clouds():
    """Loads clouds.yaml + secure.yaml, cached by the files' paths and mtimes."""
    paths = get_config_paths()
    if not paths:
        return {}

    mtimes = [os.path.getmtime(p) for p in paths]
    cached = _read_cache(paths, mtimes)
    if cached is not None:
        return cached

    merged = {}
    had_error = False
    for path in paths:
        try:
            with open(path) as f:
                data = yaml.safe_load(f)
            raw_clouds = data.get("clouds") if isinstance(data, dict) else {}
            if isinstance(raw_clouds, dict):
                merged = _merge(merged, raw_clouds)
        except (OSError, yaml.YAMLError) as e:
            had_error = True
            print(f"⚠️  Failed to read {path}: {e}", file=sys.stderr)

    clouds = _sanitize_clouds(merged)
    if not had_error:
        _write_cache(paths, mtimes, clouds)
    return clouds


def _str_field(mapping, key, default="N/A"):
    value = mapping.get(key) if isinstance(mapping, dict) else None
    return default if value is None else str(value)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    target = sys.argv[2] if len(sys.argv) > 2 else ""

    clouds = load_clouds()

    if cmd == "list-keys":
        print("\n".join(clouds.keys()))

    elif cmd == "check-key":
        print("True" if target in clouds else "False")

    elif cmd == "preview":
        cloud_name = target
        if not cloud_name:
            sys.exit(0)

        cloud = clouds.get(cloud_name) or {}
        auth = cloud.get("auth") or {}

        CYAN = "\033[1;36m"
        YELLOW = "\033[1;33m"
        GREEN = "\033[1;32m"
        BLUE = "\033[1;34m"
        MAGENTA = "\033[1;35m"
        RESET = "\033[0m"
        BOLD = "\033[1m"
        DIM = "\033[2m"

        auth_url = _str_field(auth, "auth_url", "N/A")
        project = _str_field(auth, "project_name", _str_field(auth, "project_domain_name", "N/A"))
        user = _str_field(auth, "username", "N/A")
        app_id = _str_field(auth, "application_credential_id", "")
        default_auth_type = "password" if user != "N/A" else "v3applicationcredential"
        auth_type = _str_field(cloud, "auth_type", default_auth_type)
        region = _str_field(cloud, "region_name", "N/A")
        version = _str_field(cloud, "identity_api_version", "3")
        interface = _str_field(cloud, "interface", "public")

        print(f"\n{CYAN}󱇩 OpenStack Cloud Details{RESET}")
        print(f"{DIM}{'─' * 46}{RESET}")
        print(f"{BOLD}🏷️  Name       :{RESET} {YELLOW}{cloud_name}{RESET}")
        print(f"{BOLD}🌐 Auth URL   :{RESET} {BLUE}{auth_url}{RESET}")
        if user != "N/A":
            print(f"{BOLD}👤 Username   :{RESET} {GREEN}{user}{RESET}")
        if project != "N/A":
            print(f"{BOLD}📁 Project    :{RESET} {GREEN}{project}{RESET}")
        if app_id:
            print(f"{BOLD}🔑 App Cred ID:{RESET} {GREEN}{app_id[:20]}...{RESET}")
        print(f"{BOLD}🔐 Auth Type  :{RESET} {MAGENTA}{auth_type}{RESET}")
        print(f"{BOLD}📍 Region     :{RESET} {CYAN}{region}{RESET}")
        print(f"{BOLD}🔖 API Version:{RESET} {interface} / v{version}")
        print(f"{DIM}{'─' * 46}{RESET}\n")

    elif cmd == "who":
        cloud_name = target or os.environ.get("OS_CLOUD", "")
        cloud = clouds.get(cloud_name) or {}
        auth = cloud.get("auth") or {}
        project = _str_field(auth, "project_name", _str_field(auth, "project_domain_name", "N/A"))
        print(f"🌐 Auth URL : {_str_field(auth, 'auth_url', 'N/A')}")
        print(f"📁 Project  : {project}")
        print(f"👤 User     : {_str_field(auth, 'username', 'AppCredential')}")
        print(f"📍 Region   : {_str_field(cloud, 'region_name', 'N/A')}")

    elif cmd == "list-table":
        paths = " + ".join(get_config_paths()) or "no clouds.yaml"
        print(f"📋 Configured OpenStack environments ({paths}):\n")
        print(f"{'CLOUD NAME':32s} | {'PROJECT / ID':28s} | {'USER':20s} | {'AUTH URL':35s}")
        print("-" * 125)
        for name, cfg in clouds.items():
            auth = (cfg or {}).get("auth") or {}
            proj = _str_field(
                auth,
                "project_name",
                _str_field(auth, "application_credential_id", "N/A"),
            )
            user = _str_field(auth, "username", "AppCredential")
            url = _str_field(auth, "auth_url", "N/A")
            print(f"{name:32s} | {proj:28s} | {user:20s} | {url:35s}")

if __name__ == "__main__":
    main()
