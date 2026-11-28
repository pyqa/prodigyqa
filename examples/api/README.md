# Fuzz an API from its spec

```bash
pip install 'prodigyqa[api]'
cd examples/api
prodigyqa check
```

prodigyqa imports `shop_api:app`, reads its OpenAPI spec, sends generated
requests (only `GET`, `HEAD` and `OPTIONS` unless you allow more) and checks
every response. You get four checks in one report: server errors, auth,
latency and conformance to the spec.

To see it fail, make `app` answer `500` instead of `404` for an item that
doesn't exist, and run it again. The
report gives the failing request as a `curl` line.

For an API that is already running, drop `app` and use its URL:

```bash
prodigyqa check --api http://localhost:8000/openapi.json
```
