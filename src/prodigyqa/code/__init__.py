"""Checks that read the project itself, with no app running.

``prodigyqa check --code`` (or plain ``prodigyqa check``) runs them all:

========================  =============  ==============================================
Check                     Category       What it catches
========================  =============  ==============================================
``config-files``          reliability    config that doesn't parse, duplicate keys,
                                         YAML values that aren't what they look like
``deploy-files``          reliability    Kubernetes containers without limits or
                                         probes, floating image tags, root containers
``migration-safety``      reliability    new migrations that drop tables or columns
``environment-isolation`` security       test and staging config pointing at production
``secrets``               security       credentials committed to the repository
``dependency-vulnerab…``  security       locked packages with known vulnerabilities
========================  =============  ==============================================

Each check is a pure function of the files, except the vulnerability lookup,
which asks the OSV database. A check that finds nothing to read (no manifests,
no migrations) is left out of the report rather than shown as passed.
"""

from prodigyqa.code.run import CHECKS, check_code

__all__ = ["CHECKS", "check_code"]
