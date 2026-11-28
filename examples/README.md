# Examples

Each folder shows one thing and runs on its own against a demo shop served
from `site/`, so nothing needs the internet.

| Folder | Shows | Needs |
| --- | --- | --- |
| [`reporting/`](reporting/) | Evidence and your own checks in one report | nothing extra |
| [`ui/`](ui/) | Browser tests with readable locators | `prodigyqa[ui]` |
| [`locators/`](locators/) | Named locators from a file: `ui["login.email"]` | `prodigyqa[ui]` |
| [`nfr/`](nfr/) | Every NFR in one command: `prodigyqa check` | `prodigyqa[ui]` |
| [`mcp/`](mcp/) | Test an MCP server: five gates and the `mcp_server` fixture | `prodigyqa[mcp]` |
| [`api/`](api/) | Fuzz an API from its OpenAPI spec, in-process | `prodigyqa[api]` |
| [`code/`](code/) | Check a project's files with no app running | `prodigyqa[code]` |

```bash
pip install 'prodigyqa[ui]' && playwright install chromium
pytest examples --qa-report=prodigyqa-report
prodigyqa check --tests examples/ui
prodigyqa check --tests examples/mcp   # MCP tests plus the five gates
```
