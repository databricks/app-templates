import pytest

from template_config import (
    DEFAULT_GENIE_SPACE_ID,
    DEFAULT_LAKEBASE_AUTOSCALING_ENDPOINT,
    DEFAULT_PROFILE,
    DEFAULT_SERVING_ENDPOINT,
    DEFAULT_TARGET_APP_NAME,
    REPO_ROOT,
)


def pytest_addoption(parser):
    parser.addoption("--profile", default=DEFAULT_PROFILE, help="Databricks CLI profile")
    parser.addoption(
        "--lakebase-autoscaling-endpoint",
        default=DEFAULT_LAKEBASE_AUTOSCALING_ENDPOINT,
        help="Lakebase autoscaling endpoint (e.g. projects/my-project/branches/my-branch/endpoints/primary)",
    )
    parser.addoption("--template", action="append", default=None, help="Run only these templates (repeatable)")
    parser.addoption(
        "--genie-space-id",
        default=DEFAULT_GENIE_SPACE_ID,
        help="Genie space ID for multiagent template",
    )
    parser.addoption(
        "--serving-endpoint",
        default=DEFAULT_SERVING_ENDPOINT,
        help="Serving endpoint name for multiagent template",
    )
    parser.addoption(
        "--target-app-name",
        default=DEFAULT_TARGET_APP_NAME,
        help="Target app name for the multiagent template's app-to-app CAN_USE permission",
    )
    parser.addoption(
        "--skip-local", action="store_true", default=False, help="Skip local testing"
    )
    parser.addoption(
        "--skip-deploy", action="store_true", default=False, help="Skip deploy testing"
    )
    parser.addoption(
        "--no-destroy",
        action="store_true",
        default=False,
        help="Skip bundle destroy (keep app running for inspection)",
    )
    # Quickstart e2e test options
    parser.addoption(
        "--quickstart-only",
        action="store_true",
        default=False,
        help="Skip deploy phase in quickstart e2e tests (only validate quickstart output)",
    )
    parser.addoption(
        "--git-ref",
        default=None,
        help="Test quickstart against a specific git ref (branch/commit) instead of working tree",
    )
    parser.addoption(
        "--scenario",
        action="append",
        default=None,
        help="Run only specific quickstart e2e scenarios (repeatable): fresh-and-idempotent, existing-app, lakebase-idempotent",
    )
    parser.addoption("--config", action="store", default=None,
                     help="Path to validation-config.yaml (validate_templates.py)")
    parser.addoption("--val-template", action="append", default=[],
                     help="Limit validation to these template names (repeatable)")
    parser.addoption("--val-setup-only", action="store_true", default=False,
                     help="Only ensure the shared app exists; skip deploy/verify")
    parser.addoption("--val-force-build", action="store_true", default=False,
                     help="Build-only (npm ci + npm run build) every template with a "
                          "package.json, regardless of verify mode; skip the rest")
    parser.addoption("--val-verify-as", action="store", default=None,
                     choices=["html", "spa", "mcp", "api", "obo"],
                     help="Override every selected template's verify mode and run the "
                          "deploy path with it (e.g. spa for build/OBO templates)")
    parser.addoption("--val-bundle-chatbot-ui", action="store_true", default=False,
                     help="Vendor this checkout's e2e-chatbot-app-next into templates that "
                          "otherwise clone it from GitHub main at startup (Python agents, "
                          "agent-langchain-ts), to test chatbot changes in its consumers")
    parser.addoption("--val-scan", action="store", default="enforce",
                     choices=["enforce", "strict", "off"],
                     help="After each deploy, read the Apps security scan of the deployment. "
                          "enforce (default): fail on ERROR findings; strict: also fail when "
                          "the platform produced no scan result; off: skip")
    parser.addoption("--target", action="store", default="local",
                     choices=["local", "deployed"], help="functional_test.py target")


@pytest.fixture
def profile(request):
    return request.config.getoption("--profile")


@pytest.fixture
def lakebase_autoscaling_endpoint(request):
    return request.config.getoption("--lakebase-autoscaling-endpoint")


@pytest.fixture
def repo_root():
    return REPO_ROOT


def pytest_runtest_logreport(report):
    # Record the outcome of the "call" phase (and setup-only skips) for the
    # validation-runner tests — the per-template serve checks AND the deployed
    # crash-handling cases. Ignore everything else (e.g. agent e2e).
    is_val = "validate_templates.py::test_validate_template" in report.nodeid
    is_crash = "validate_templates.py::test_crash_diagnostics_deployed" in report.nodeid
    if not (is_val or is_crash):
        return
    if report.when == "call" or (report.when == "setup" and report.outcome == "skipped"):
        store = getattr(pytest, "_val_results", None)
        if store is None:
            store = pytest._val_results = {}
        # nodeid ends with [<param>]
        name = report.nodeid.split("[", 1)[1].rstrip("]") if "[" in report.nodeid else report.nodeid
        key = f"crash-{name}" if is_crash else name
        store[key] = {
            "outcome": report.outcome,
            "duration": getattr(report, "duration", 0.0),
            "crash": is_crash,
        }


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    store = getattr(pytest, "_val_results", None)
    if store:
        from pathlib import Path

        from validate_templates import render_report
        from validation_config import DEFAULT_CONFIG_PATH, load_validation_config

        cfg_path = Path(config.getoption("--config") or DEFAULT_CONFIG_PATH)
        cfg = load_validation_config(cfg_path, resolve_workspace_root=False)
        verify_by_name = {t.name: t.verify for t in cfg.templates}

        rows = []
        for name, res in store.items():
            if res.get("crash"):
                rows.append({
                    "template": f"crash-example-{name.replace('crash-', '')}",
                    "mode": "deploy", "verify": "crash",
                    "outcome": res["outcome"], "duration": res["duration"],
                })
                continue
            verify = verify_by_name.get(name, "?")
            if config.getoption("--val-force-build"):
                verify = "build"
            elif config.getoption("--val-verify-as"):
                verify = config.getoption("--val-verify-as")
            mode = "build" if verify == "build" else "deploy"
            # Bundle-only templates deploy an app.yaml synthesized from databricks.yml.
            if mode == "deploy" and not (REPO_ROOT / name / "app.yaml").exists():
                mode = "deploy (app.yaml synthesized)"
            rows.append({
                "template": name, "mode": mode, "verify": verify,
                "outcome": res["outcome"], "duration": res["duration"],
                "scan": (getattr(pytest, "_val_scans", None) or {}).get(name, ""),
            })
        report_md = render_report(rows)
        out = Path(__file__).parent / "logs" / "validation-report.md"
        out.parent.mkdir(exist_ok=True)
        out.write_text(report_md)
        terminalreporter.write_line(f"\nValidation report written to {out}")

    functional_results = getattr(pytest, "_functional_results", None)
    if functional_results:
        from pathlib import Path

        from functional_report import render_functional_report

        out = Path(__file__).parent / "logs" / "functional-report.md"
        out.parent.mkdir(exist_ok=True)
        out.write_text(render_functional_report(functional_results))
        terminalreporter.write_line(f"\nFunctional report written to {out}")
