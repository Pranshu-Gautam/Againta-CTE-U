#!/usr/bin/env python3
"""Verify the repository scaffold.

Checks structure, project metadata validity, and that every relative link in the
Markdown docs resolves to a real path. Application behavior is covered by the
test suites.

    python scripts/check_scaffold.py
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_DIRS = [
    "backend/app/agent/prompts",
    "backend/app/api",
    "backend/app/domain",
    "backend/app/eligibility",
    "backend/app/observability",
    "backend/app/patient",
    "backend/app/rendering",
    "backend/app/repositories",
    "backend/app/trials",
    "demo/fixtures",
    "demo/run-snapshots",
    "docs/decisions",
    "docs/reference",
    "frontend/src/app",
    "frontend/src/components/conversation",
    "frontend/src/components/demo",
    "frontend/src/components/patient-profile",
    "frontend/src/components/trials",
    "frontend/src/lib",
    "scripts",
    "tests/behavior",
    "tests/fixtures",
    "tests/integration",
    "tests/fixtures/registry",
    "tests/unit",
]

REQUIRED_FILES = [
    ".env.example",
    ".gitignore",
    "Makefile",
    "README.md",
    "backend/Dockerfile",
    "backend/pyproject.toml",
    "backend/app/agent/contracts.py",
    "backend/app/domain/actions.py",
    "backend/app/domain/common.py",
    "backend/app/observability/metrics.py",
    "backend/app/observability/trace.py",
    "backend/app/domain/concepts.py",
    "backend/app/domain/eligibility.py",
    "backend/app/domain/patient.py",
    "backend/app/domain/state.py",
    "backend/app/domain/trial.py",
    "backend/app/api/schemas.py",
    "backend/app/api/sessions.py",
    "backend/app/api/views.py",
    "backend/app/composition.py",
    "backend/app/config.py",
    "backend/app/main.py",
    "backend/app/rendering/result_renderer.py",
    "backend/app/repositories/session_store.py",
    "backend/app/agent/executor.py",
    "backend/app/agent/model.py",
    "backend/app/agent/orchestrator.py",
    "backend/app/agent/progress.py",
    "backend/app/agent/projector.py",
    "backend/app/agent/runtime.py",
    "backend/app/agent/validator.py",
    "backend/app/agent/prompts/evaluator.py",
    "backend/app/agent/prompts/orchestrator.py",
    "backend/app/agent/prompts/reconciler.py",
    "backend/app/eligibility/deterministic.py",
    "backend/app/eligibility/evaluator.py",
    "backend/app/eligibility/invalidation.py",
    "backend/app/patient/patch.py",
    "backend/app/patient/reconciler.py",
    "backend/app/trials/client.py",
    "backend/app/trials/eligibility_parser.py",
    "backend/app/trials/normalizer.py",
    "demo/README.md",
    "docker-compose.yml",
    "docs/architecture.md",
    "docs/README.md",
    "docs/demo.md",
    "docs/eligibility-and-safety.md",
    "docs/evaluation.md",
    "docs/foundations-and-domain.md",
    "docs/limitations.md",
    "docs/privacy-and-human-control.md",
    "docs/role-alignment.md",
    "docs/decisions/README.md",
    "docs/reference/README.md",
    "docs/reference/master-implementation-spec.md",
    "frontend/Dockerfile",
    "frontend/eslint.config.mjs",
    "frontend/next.config.mjs",
    "frontend/src/app/page.tsx",
    "frontend/src/components/Intake.tsx",
    "frontend/src/components/Results.tsx",
    "frontend/src/components/demo/DemoPanel.tsx",
    "frontend/src/lib/api.ts",
    "frontend/src/lib/useSession.ts",
    "frontend/vitest.config.ts",
    "frontend/package.json",
    "frontend/tsconfig.json",
    "pyproject.toml",
    "tests/README.md",
    "tests/fixtures/builders.py",
    "tests/fixtures/model_support.py",
    "tests/fixtures/registry_support.py",
]

# Every backend package must be importable and self-documenting.
REQUIRED_INIT_PACKAGES = [
    "backend/app",
    "backend/app/agent",
    "backend/app/agent/prompts",
    "backend/app/api",
    "backend/app/domain",
    "backend/app/eligibility",
    "backend/app/observability",
    "backend/app/patient",
    "backend/app/rendering",
    "backend/app/repositories",
    "backend/app/trials",
]

REQUIRED_ADRS = [
    "001-single-orchestrator",
    "002-one-action-per-cycle",
    "003-provenance-backed-state",
    "004-hybrid-eligibility",
    "005-bounded-autonomy",
    "006-search-vs-inspection",
    "007-no-agent-framework",
    "008-data-minimisation-and-observability",
    "009-foundations-vs-domain",
    "010-production-stack-mapping",
]

# Values that must survive into .env.example, per master spec section 46.
REQUIRED_ENV_KEYS = [
    "OPENAI_API_KEY",
    "ORCHESTRATOR_MODEL",
    "PROFILE_MODEL",
    "ELIGIBILITY_MODEL",
    "ORCHESTRATOR_REASONING",
    "PROFILE_REASONING",
    "ELIGIBILITY_REASONING",
    "CLINICAL_TRIALS_BASE_URL",
    "AGENT_MAX_STEPS",
    "AGENT_MAX_SEARCHES",
    "AGENT_MAX_INSPECTIONS",
    "AGENT_MAX_CLARIFICATIONS",
    "AGENT_MAX_TRIALS_PER_INSPECTION",
    "REGISTRY_MODE",
]

MD_LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")

failures: list[str] = []
checks_run = 0


def check(condition: bool, message: str) -> None:
    global checks_run
    checks_run += 1
    if not condition:
        failures.append(message)


def check_structure() -> None:
    for rel in REQUIRED_DIRS:
        check((ROOT / rel).is_dir(), f"missing directory: {rel}")
    for rel in REQUIRED_FILES:
        path = ROOT / rel
        check(path.is_file(), f"missing file: {rel}")
        if path.is_file():
            check(path.stat().st_size > 0, f"empty file: {rel}")


def check_packages() -> None:
    for rel in REQUIRED_INIT_PACKAGES:
        init = ROOT / rel / "__init__.py"
        check(init.is_file(), f"missing __init__.py: {rel}")
        if init.is_file():
            text = init.read_text(encoding="utf-8").lstrip()
            check(
                text.startswith('"""'),
                f"package has no module docstring: {rel}/__init__.py",
            )


def check_adrs() -> None:
    index = (ROOT / "docs/decisions/README.md").read_text(encoding="utf-8")
    for slug in REQUIRED_ADRS:
        path = ROOT / "docs/decisions" / f"{slug}.md"
        check(path.is_file(), f"missing ADR: {slug}.md")
        check(slug in index, f"ADR not listed in decisions/README.md: {slug}")


def check_project_metadata() -> None:
    backend_toml = ROOT / "backend/pyproject.toml"
    if backend_toml.is_file():
        data = tomllib.loads(backend_toml.read_text(encoding="utf-8"))
        check("project" in data, "backend/pyproject.toml has no [project] table")
        check(
            data.get("project", {}).get("requires-python", "").startswith(">=3.12"),
            "backend/pyproject.toml does not require Python >= 3.12",
        )
        check(
            "dev" in data.get("project", {}).get("optional-dependencies", {}),
            "backend/pyproject.toml has no [dev] optional-dependency group",
        )

    root_toml = ROOT / "pyproject.toml"
    if root_toml.is_file():
        data = tomllib.loads(root_toml.read_text(encoding="utf-8"))
        tools = data.get("tool", {})
        for tool in ("pytest", "ruff", "mypy"):
            check(tool in tools, f"pyproject.toml has no [tool.{tool}] configuration")

    pkg_json = ROOT / "frontend/package.json"
    if pkg_json.is_file():
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
        for script in ("dev", "build", "typecheck"):
            check(
                script in data.get("scripts", {}),
                f"frontend/package.json has no '{script}' script",
            )
        check("next" in data.get("dependencies", {}), "frontend/package.json missing next")


def check_env_example() -> None:
    path = ROOT / ".env.example"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    keys = {
        line.split("=", 1)[0].strip()
        for line in text.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    }
    for key in REQUIRED_ENV_KEYS:
        check(key in keys, f".env.example missing key: {key}")

    secret = next(
        (
            line
            for line in text.splitlines()
            if line.startswith("OPENAI_API_KEY=") and line.strip() != "OPENAI_API_KEY="
        ),
        None,
    )
    check(secret is None, ".env.example appears to contain a real secret value")


def check_no_committed_env() -> None:
    """A local .env is expected. A *tracked* one is a leaked credential."""
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    check(".env" in [line.strip() for line in gitignore], ".gitignore does not ignore .env")

    if not (ROOT / ".env").exists():
        return
    try:
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", ".env"],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )
    except (OSError, FileNotFoundError):  # pragma: no cover - git may be absent
        return
    check(tracked.returncode != 0, ".env is tracked by git; credentials would be committed")


def check_markdown_links() -> None:
    docs = sorted(ROOT.glob("*.md")) + sorted(ROOT.glob("docs/**/*.md"))
    docs += [ROOT / "tests/README.md", ROOT / "demo/README.md"]
    for doc in docs:
        if not doc.is_file() or doc.name == "master-implementation-spec.md":
            continue
        for target in MD_LINK.findall(doc.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            resolved = (doc.parent / target.split("#", 1)[0]).resolve()
            check(
                resolved.exists(),
                f"broken link in {doc.relative_to(ROOT).as_posix()}: {target}",
            )


def main() -> int:
    check_structure()
    check_packages()
    check_adrs()
    check_project_metadata()
    check_env_example()
    check_no_committed_env()
    check_markdown_links()

    if failures:
        print(f"scaffold check FAILED -- {len(failures)} of {checks_run} checks failed\n")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    print(f"scaffold check passed -- {checks_run} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
