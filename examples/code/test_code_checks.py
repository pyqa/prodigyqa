"""The project checks as a library: what `prodigyqa check --code` finds here.

The vulnerability lookup is left out so this runs without a network.
"""

from pathlib import Path

from prodigyqa.code import check_code
from prodigyqa.config import load_config
from prodigyqa.results import Status

HERE = Path(__file__).parent


def test_the_example_project_has_the_problems_its_comments_describe() -> None:
    settings = load_config(HERE).code
    results = {
        check.name: check
        for check in check_code(HERE, settings)
        if check.name != "dependency-vulnerabilities"
    }
    assert results["deploy-files"].status is Status.FAILED  # no memory limit
    assert results["environment-isolation"].status is Status.FAILED  # live database
    assert results["config-files"].status is Status.WARNED  # NO and 17:30
    assert results["secrets"].status is Status.PASSED
    rules = {f.rule for f in results["deploy-files"].findings}
    assert rules == {"floating-image", "no-memory-limit", "no-readiness-probe"}
