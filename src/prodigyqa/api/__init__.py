"""Fuzz APIs from their spec: server errors, auth, latency and conformance in one go.

.. code-block:: bash

    prodigyqa check --api https://staging.example.com/openapi.json

Schemathesis generates requests from an OpenAPI or GraphQL spec and checks every
response; :func:`api_checks` turns its reports into four checks in the same run
as your tests and pages. Only safe methods are sent unless you allow more.

Needs the ``api`` extra: ``pip install 'prodigyqa[api]'``.
"""

from prodigyqa.api.checks import Failure, api_checks, group_of, parse_junit
from prodigyqa.api.run import check_apis, fuzz_spec

__all__ = ["Failure", "api_checks", "check_apis", "fuzz_spec", "group_of", "parse_junit"]
