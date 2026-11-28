# Check a project's own files

```bash
pip install 'prodigyqa[code]'
cd examples/code
prodigyqa check
```

No app runs. prodigyqa reads this folder's config, Kubernetes manifest,
migration and lock file, and reports what would go wrong once they ship:

- `k8s/web.yaml`: a floating `:latest` image, no memory limit, no readiness
  probe. The memory limit fails; the other two warn.
- `config/staging.yaml`: staging points at the live database (listed in
  `prodigyqa.toml` as `live_markers`), and at a host named `prod`.
- `config/shipping.yaml`: `NO` is false and `17:30` is a number in YAML 1.1.
- `migrations/0002_drop_nickname.sql`: drops a column. On a branch that adds
  it, this fails; on its own, it warns.
- `requirements.txt`: Jinja2 3.1.2 has known vulnerabilities; the report
  names the version that fixes them.

`test_code_checks.py` runs the same checks from Python.
