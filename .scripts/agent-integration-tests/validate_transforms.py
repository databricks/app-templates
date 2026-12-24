"""Pure source transforms + parsing for deploy validation."""
from __future__ import annotations

import json
import re
from urllib.parse import urljoin

import yaml


def neutralize_app_yaml(text: str) -> str:
    """Make an app.yaml deployable on a resource-less shared app (legacy).

    - Every env entry using ``valueFrom`` becomes ``value: "placeholder"``.
    - The top-level ``resources`` block is removed.

    Only use this when the shared app has NO resources bound. When the shared
    app has the resource keys the templates expect, use
    :func:`resource_aware_app_yaml` instead so the ``valueFrom`` refs resolve.
    """
    doc = yaml.safe_load(text) or {}
    doc.pop("resources", None)
    for entry in doc.get("env", []) or []:
        if "valueFrom" in entry:
            entry.pop("valueFrom")
            entry["value"] = "placeholder"
    return yaml.safe_dump(doc, sort_keys=False, default_flow_style=False)


# Template resource keys that name the same kind of resource as one of the
# shared app's bound keys (see validation-config.yaml) under another name.
RESOURCE_KEY_ALIASES = {"files": "uc-volume"}


def resource_aware_app_yaml(text: str) -> str:
    """Prepare an app.yaml for a shared app that HAS the expected resources bound.

    Preserves ``env`` (including every ``valueFrom`` ref, so the shared app's
    bound resources resolve; refs in RESOURCE_KEY_ALIASES are renamed to the
    shared app's key) and only drops a top-level ``resources`` block — resource
    bindings are owned by the shared app's own config, not the deployed source,
    so a source-level block would conflict.
    """
    doc = yaml.safe_load(text) or {}
    doc.pop("resources", None)
    for entry in doc.get("env") or []:
        ref = entry.get("valueFrom")
        if ref in RESOURCE_KEY_ALIASES:
            entry["valueFrom"] = RESOURCE_KEY_ALIASES[ref]
    return yaml.safe_dump(doc, sort_keys=False, default_flow_style=False)


_ASSET_RE = re.compile(
    r'(?:src|href)\s*=\s*["\']([^"\']+\.(?:js|css))(?:\?[^"\']*)?["\']',
    re.IGNORECASE,
)


def parse_spa_assets(html: str, base_url: str) -> list[str]:
    """Extract referenced .js/.css asset URLs from served HTML, absolutized."""
    seen: dict[str, None] = {}
    for ref in _ASSET_RE.findall(html):
        url = ref if ref.startswith(("http://", "https://")) else urljoin(base_url + "/", ref)
        seen.setdefault(url, None)
    return list(seen)


def parse_mcp_response(body: str) -> dict:
    """Return the JSON-RPC message in an MCP streamable-HTTP response body.

    The server answers either `application/json` (the message itself) or
    `text/event-stream` (one or more `data: {...}` lines). For SSE, the last
    message carrying a `result` or `error` is the reply. Pure, so unit-testable.
    """
    text = (body or "").strip()
    if text.startswith("{"):
        return json.loads(text)
    reply: dict = {}
    for line in text.splitlines():
        if line.startswith("data:"):
            data = line[len("data:"):].strip()
            if not data:
                continue
            msg = json.loads(data)
            if "result" in msg or "error" in msg:
                reply = msg
    if not reply:
        raise ValueError(f"no JSON-RPC reply in MCP response: {text[:300]}")
    return reply


def _unwrap_json_strings(value, depth: int = 0):
    """Replace every string that holds a JSON object/array with the parsed value.

    MCP tools often return their payload as a JSON string (`content[].text`), and
    a tool that calls an HTTP API may nest the API's own body as a JSON string in
    turn, so unwrap recursively (bounded) before matching.
    """
    if depth > 5:
        return value
    if isinstance(value, str):
        s = value.strip()
        if s[:1] in ("{", "["):
            try:
                return _unwrap_json_strings(json.loads(s), depth + 1)
            except ValueError:
                return value
        return value
    if isinstance(value, dict):
        return {k: _unwrap_json_strings(v, depth) for k, v in value.items()}
    if isinstance(value, list):
        return [_unwrap_json_strings(v, depth) for v in value]
    return value


def mcp_result_text(reply: dict) -> str:
    """A searchable text form of a JSON-RPC tools/call reply.

    Tools return their payload as `structuredContent` and/or as JSON inside
    `content[].text`, sometimes with further JSON nested in string fields. Unwrap
    all of it and re-encode with ``json.dumps`` defaults, so a config `expect` like
    ``'"ok": true'`` matches regardless of nesting or the server's spacing. Plain
    (non-JSON) text, e.g. a tool error message, is kept as-is.
    """
    body = reply.get("result", reply.get("error")) or {}
    return json.dumps(_unwrap_json_strings(body))


_INTERPOLATION = "${"


def _literal(value, where: str) -> str:
    """A bundle string as a literal app.yaml value, or raise on `${...}`.

    The harness does not evaluate bundle interpolations (``${var.*}``,
    ``${resources.*}``, ``${bundle.*}``), so one left in the output would reach the
    app as the literal text. Fail here with the location instead.
    """
    text = str(value).lower() if isinstance(value, bool) else str(value)
    if _INTERPOLATION in text:
        raise ValueError(
            f"{where} = {text!r} uses a bundle interpolation, which the deploy-validation "
            "harness can't resolve. Write the literal value in databricks.yml, or give the "
            "template an app.yaml."
        )
    return text


def app_yaml_from_bundle(databricks_yml: str) -> str | None:
    """Build an app.yaml from a bundle's single app `config`, or None if it has no command.

    Bundle-only templates (no app.yaml) can't be deployed to the shared app by a
    source deploy, which reads the run command and env from app.yaml. Their
    databricks.yml carries the same thing under resources.apps.<key>.config, so
    write it out: `command` as-is, and each env entry's `value` (coerced to a string,
    as app.yaml requires) or `value_from`, which becomes app.yaml's `valueFrom`. A
    `valueFrom` resolves against the shared app's resource keys, so template keys
    the shared app binds under another name are mapped with validation-config's
    `replace` (applied after this, by prepare_source's caller). Everything else in
    `config` and the bundle's `resources` / `targets` is not used.

    Raises ValueError for a bundle with several apps, an env entry that doesn't have
    exactly one of `value`/`value_from`, or a `${...}` interpolation.
    """
    cfg = yaml.safe_load(databricks_yml) or {}
    apps = ((cfg.get("resources") or {}).get("apps") or {})
    if not apps:
        return None
    if len(apps) != 1:
        raise ValueError(
            f"bundle declares {len(apps)} apps ({', '.join(apps)}); app.yaml can only be "
            "synthesized for a single-app bundle"
        )
    key, app = next(iter(apps.items()))
    config = (app or {}).get("config") or {}
    if not config.get("command"):
        return None
    path = f"resources.apps.{key}.config"
    command = config["command"]
    if isinstance(command, list):
        command = [_literal(c, f"{path}.command") for c in command]
    else:
        command = _literal(command, f"{path}.command")
    env = []
    for i, entry in enumerate(config.get("env") or []):
        where = f"{path}.env[{i}]"
        has_value, has_ref = "value" in entry, "value_from" in entry
        if has_value == has_ref:
            raise ValueError(f"{where} needs exactly one of `value` or `value_from`")
        out = {"name": _literal(entry["name"], f"{where}.name")}
        if has_ref:
            out["valueFrom"] = _literal(entry["value_from"], f"{where}.value_from")
        else:
            out["value"] = _literal(entry["value"], f"{where}.value")
        env.append(out)
    return yaml.safe_dump({"command": command, "env": env}, sort_keys=False, default_flow_style=False)


# Scan statuses from the Apps API (`AppDeploymentScanStatus`, prefix stripped) that mean the
# platform produced a usable result for the deployment.
SCAN_RESULT_STATUSES = {"CLEAN", "FINDINGS"}


def evaluate_scan(status: str, findings: list[dict], mode: str = "enforce") -> tuple[bool, str]:
    """Judge a deployment's Apps security scan. Pure, so unit-testable.

    `status` is the deployment's `scan_status` without the `APP_DEPLOYMENT_SCAN_STATUS_`
    prefix; `findings` are `{rule, severity, path, line, suppressed}` dicts with severity
    `ERROR` / `WARNING` / `INFO`. A finding suppressed in source (a `noscan` comment; the
    platform keeps it listed with `suppressed_in_source: true`) is counted in the summary
    but never fails a mode. Modes:
      - `enforce`: fail on any ERROR finding, and on FINDINGS whose findings couldn't be
        read (an empty list), since one of them could be an ERROR. No usable result
        (UNAVAILABLE, PARTIAL, NOT_SCANNED, UNSPECIFIED) is reported but passes: that's
        the platform's side.
      - `strict`: also fail when there's no usable result.
      - `off`: always pass.
    Returns (ok, one-line summary).
    """
    suppressed = [f for f in findings if f.get("suppressed")]
    active = [f for f in findings if not f.get("suppressed")]
    errors = [f for f in active if f.get("severity") == "ERROR"]
    others = [f for f in active if f.get("severity") != "ERROR"]

    def where(fs):
        return ", ".join(f"{f.get('rule')} at {f.get('path')}:{f.get('line')}" for f in fs)

    unreadable = status == "FINDINGS" and not findings
    if status == "CLEAN":
        summary = "clean"
    elif unreadable:
        summary = "findings reported, but they couldn't be read (scanFindings returned none)"
    elif status == "FINDINGS":
        parts = [f"{len(errors)} error(s)" if errors else "", f"{len(others)} warning/info" if others else "",
                 f"{len(suppressed)} suppressed in source" if suppressed else ""]
        summary = "findings: " + ", ".join(p for p in parts if p)
    else:
        summary = f"no scan result ({status})"
    if errors:
        summary += f" [{where(errors)}]"
    elif others:
        summary += f" [{where(others)}]"

    if mode == "off":
        return True, summary
    if errors or unreadable:
        return False, summary
    if mode == "strict" and status not in SCAN_RESULT_STATUSES:
        return False, summary
    return True, summary
