"""Project settings for prodigyqa, read from ``pyproject.toml`` or ``prodigyqa.toml``.

Everything has a default, so most projects need no config at all. When you do
need one, it lives next to your other tool settings:

.. code-block:: toml

    [tool.prodigyqa]
    urls = ["https://staging.example.com/"]
    profile = "release"

    [tool.prodigyqa.thresholds]
    lcp_ms = 3000

    [tool.prodigyqa.mcp]
    servers = ["uv run python server.py"]

    [tool.prodigyqa.api]
    specs = ["https://staging.example.com/openapi.json"]

    [[tool.prodigyqa.data]]
    expected = "tests/golden/orders.csv"
    actual = "out/orders.csv"
    key = ["order_id"]

A ``prodigyqa.toml`` file takes the same keys without the ``[tool.prodigyqa]``
prefix, and wins over ``pyproject.toml`` when both exist.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prodigyqa.nfr.checks import Thresholds

_KEYS = {
    "urls",
    "profile",
    "report",
    "thresholds",
    "locators",
    "mcp",
    "api",
    "code",
    "data",
    "crawl",
    "ai",
    "backend",
    "selenium",
    "executor",
    "visual",
}
_MCP_KEYS = {"servers", "scenarios", "contracts", "env", "ignore"}
_CODE_KEYS = {"exclude", "ignore", "skip", "allow_destructive", "live_markers", "ignore_hosts"}
_API_KEYS = {"specs", "base_url", "app", "methods", "headers", "examples", "max_time_s", "ignore"}
_AI_KEYS = {"budget_usd", "tokens_per_test", "prices", "hosts"}
_CRAWL_KEYS = {"max_pages", "words", "exclude", "external"}
_SELENIUM_KEYS = {"browser", "headless", "remote_url", "timeout_s"}
_VISUAL_KEYS = {"baselines", "tolerance", "threshold", "mask"}
BACKENDS = ("playwright", "selenium")
SELENIUM_BROWSERS = ("chrome", "firefox", "edge")
_DATA_KEYS = {"expected", "actual", "key", "ignore", "tolerance", "sheet"}
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
DEFAULT_SCENARIOS = "mcp-scenarios.toml"


class ConfigError(ValueError):
    """The config file has a mistake. The message says where and how to fix it."""


@dataclass(frozen=True, slots=True)
class MCPConfig:
    """Settings for MCP server testing, from ``[tool.prodigyqa.mcp]``.

    Attributes:
        servers: Targets to check: URLs or command lines.
        scenarios: The scenario file. Defaults to ``mcp-scenarios.toml`` when it exists.
        contracts: Directory for approved contracts, one JSON file per server.
        env: Names of environment variables a stdio server needs, beyond the
            safe defaults. Values come from your environment, never from config.
        ignore: Tool-poisoning rule ids to leave out, for a known false positive.
    """

    servers: tuple[str, ...] = ()
    scenarios: str = ""
    contracts: str = "prodigyqa-contracts"
    env: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class APIConfig:
    """Settings for API fuzzing, from ``[tool.prodigyqa.api]``.

    Attributes:
        specs: OpenAPI or GraphQL specs to fuzz: URLs, or paths relative to the config.
        base_url: Where the API is, when a spec is a file or names another server.
        app: A Python WSGI or ASGI app as ``module:attribute``, tested in-process
            with no server. Specs are then paths on the app, like ``/openapi.json``.
        methods: HTTP methods to send. Only safe ones by default, so fuzzing never
            creates, changes or deletes data unless you allow it. ``["*"]`` allows all.
        headers: Headers for every request. Write secrets as ``${NAME}`` so the
            value comes from your environment, never from the config.
        examples: Generated cases per operation and phase.
        max_time_s: Keep fuzzing each spec for this many seconds. Unset, the run
            stops once the examples are done, which takes seconds on most APIs.
        ignore: Failure codes to leave out, such as ``"ST103"``.
    """

    specs: tuple[str, ...] = ()
    base_url: str = ""
    app: str = ""
    methods: tuple[str, ...] = SAFE_METHODS
    headers: tuple[tuple[str, str], ...] = ()
    examples: int = 50
    max_time_s: float | None = None
    ignore: tuple[str, ...] = ()

    @property
    def all_methods(self) -> bool:
        """Whether every method, including the ones that change data, may be sent."""
        return "*" in self.methods


@dataclass(frozen=True, slots=True)
class CodeConfig:
    """Settings for the checks that read the project, from ``[tool.prodigyqa.code]``.

    Every key is optional: the checks run with no config at all.

    Attributes:
        exclude: Glob patterns of files to leave out, like ``"tests/fixtures/*"``.
        ignore: Rule ids or advisory ids to leave out, like ``"floating-image"``
            or ``"GHSA-xxxx-xxxx-xxxx"``, for a known false positive.
        skip: Whole checks to leave out, like ``"deploy-files"``.
        allow_destructive: Migration files allowed to drop data, for a contract
            step you have planned.
        live_markers: Text that only ever appears in production settings, such as
            your live database host. Test and staging config that contains it fails.
        ignore_hosts: Hosts that look like production but aren't, such as a
            shared read-only service.
    """

    exclude: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()
    skip: tuple[str, ...] = ()
    allow_destructive: tuple[str, ...] = ()
    live_markers: tuple[str, ...] = ()
    ignore_hosts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """What a model costs, in USD per million tokens.

    ``model`` matches by prefix, so ``"gpt-5-mini"`` also prices dated versions.
    """

    model: str
    input: float
    output: float


@dataclass(frozen=True, slots=True)
class AIConfig:
    """Budgets for the model calls tests make, from ``[tool.prodigyqa.ai]``.

    Attributes:
        budget_usd: The most the whole run may spend; over it fails. Needs ``prices``.
        tokens_per_test: Tokens one test may use before it warns.
        prices: What each model costs, since prices change and differ by plan.
        hosts: Your own model gateways, read as OpenAI-compatible APIs.
    """

    budget_usd: float | None = None
    tokens_per_test: int | None = None
    prices: tuple[ModelPrice, ...] = ()
    hosts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CrawlConfig:
    """Settings for crawling, from ``[tool.prodigyqa.crawl]``.

    Having the table at all turns crawling on for the ``urls`` in the config,
    like ``--crawl`` on the command line.

    Attributes:
        enabled: Whether to crawl from the start pages.
        max_pages: Pages to visit in all, start pages included.
        words: Words the spelling check should accept, such as product names,
            or ``.txt`` files of them (one per line), relative to the config.
        exclude: URL or path patterns not to visit or follow, like ``"/admin/*"``.
        external: Whether to follow links to other sites.
    """

    enabled: bool = False
    max_pages: int = 25
    words: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    external: bool = True


@dataclass(frozen=True, slots=True)
class SeleniumConfig:
    """Settings for the Selenium backend, from ``[tool.prodigyqa.selenium]``.

    Attributes:
        browser: ``"chrome"``, ``"firefox"`` or ``"edge"``.
        headless: Run the browser without a window.
        remote_url: A Selenium Grid, like ``"http://grid:4444"``. Empty runs the
            browser on this machine. Write secrets as ``${NAME}`` so they come
            from your environment, never from the config.
        timeout_s: How long finding an element, acting on it or an
            ``expect`` waits before it fails.
    """

    browser: str = "chrome"
    headless: bool = True
    remote_url: str = ""
    timeout_s: float = 10.0


@dataclass(frozen=True, slots=True)
class VisualConfig:
    """Settings for the visual check, from ``[tool.prodigyqa.visual]``.

    Attributes:
        baselines: The directory of approved screenshots, relative to the
            config file. Commit it with the code.
        tolerance: The share of pixels, from 0 to 1, that may change before
            the check fails. The default, 0.001, is one pixel in a thousand.
        threshold: How far a pixel's colour may move, from 0 to 1, before it
            counts as changed, so anti-aliasing doesn't.
        mask: CSS selectors of parts to leave out on every page, like a clock.
    """

    baselines: str = "prodigyqa-baselines"
    tolerance: float = 0.001
    threshold: float = 0.1
    mask: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExecutorConfig:
    """Where ``prodigyqa check`` runs, from ``[tool.prodigyqa.executor]``.

    Attributes:
        name: An executor's name, like ``"local"`` or ``"docker"``. Empty runs
            the check in this process, as before.
        timeout_s: How long the whole run may take before it is stopped.
        options: The table's other keys, handed to the executor as it starts,
            like ``image`` for ``docker``. Each executor says which it takes.
    """

    name: str = ""
    timeout_s: float = 1800.0
    options: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class DataPair:
    """One comparison from ``[[tool.prodigyqa.data]]``.

    Attributes:
        expected: The approved file, relative to the config file.
        actual: The file to check, relative to the config file.
        key: Column(s) that identify a row, so row order doesn't matter.
        ignore: Columns, JSON keys or JSON paths (``$.meta.generated``) to leave out.
        tolerance: How far apart two numbers may be and still count as equal.
        sheet: The Excel sheet to compare; every sheet when empty.
    """

    expected: str
    actual: str
    key: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()
    tolerance: float = 0.0
    sheet: str = ""


@dataclass(frozen=True, slots=True)
class Config:
    """Settings after defaults are applied."""

    urls: tuple[str, ...] = ()
    profile: str = "default"
    report: str = "prodigyqa-report"
    thresholds: Thresholds = field(default_factory=Thresholds)
    locators: tuple[str, ...] = ()
    mcp: MCPConfig = field(default_factory=MCPConfig)
    api: APIConfig = field(default_factory=APIConfig)
    code: CodeConfig = field(default_factory=CodeConfig)
    data: tuple[DataPair, ...] = ()
    crawl: CrawlConfig = field(default_factory=CrawlConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    backend: str = "playwright"
    selenium: SeleniumConfig = field(default_factory=SeleniumConfig)
    executor: ExecutorConfig = field(default_factory=ExecutorConfig)
    visual: VisualConfig = field(default_factory=VisualConfig)
    source: Path | None = None

    @property
    def base(self) -> Path:
        """The directory relative paths in the config are read from."""
        return self.source.parent if self.source else Path.cwd()

    def scenario_file(self) -> Path | None:
        """The MCP scenario file to use, or None when there isn't one."""
        if self.mcp.scenarios:
            return self.base / self.mcp.scenarios
        default = self.base / DEFAULT_SCENARIOS
        return default if default.is_file() else None


def _table(path: Path) -> dict[str, Any] | None:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        msg = f"{path}: {exc}"
        raise ConfigError(msg) from exc
    if path.name == "pyproject.toml":
        table = data.get("tool", {}).get("prodigyqa")
        return table if isinstance(table, dict) else None
    return data


def find_config_file(start: Path) -> Path | None:
    """Return the nearest ``prodigyqa.toml`` or ``pyproject.toml`` with a prodigyqa table."""
    for directory in (start, *start.parents):
        own = directory / "prodigyqa.toml"
        if own.is_file():
            return own
        pyproject = directory / "pyproject.toml"
        if pyproject.is_file() and _table(pyproject) is not None:
            return pyproject
    return None


def _strings(value: Any, key: str, path: Path) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(value)
    msg = f"{path}: {key} must be a string or a list of strings."
    raise ConfigError(msg)


def _mcp(raw: Any, path: Path) -> MCPConfig:
    if not isinstance(raw, dict):
        msg = f"{path}: mcp must be a table, like [tool.prodigyqa.mcp]."
        raise ConfigError(msg)
    unknown = sorted(set(raw) - _MCP_KEYS)
    if unknown:
        msg = (
            f"{path}: unknown mcp key(s) {', '.join(unknown)}. "
            f"Valid keys: {', '.join(sorted(_MCP_KEYS))}."
        )
        raise ConfigError(msg)
    return MCPConfig(
        servers=_strings(raw.get("servers", []), "mcp.servers", path),
        scenarios=str(raw.get("scenarios", "")),
        contracts=str(raw.get("contracts", "prodigyqa-contracts")),
        env=_strings(raw.get("env", []), "mcp.env", path),
        ignore=_strings(raw.get("ignore", []), "mcp.ignore", path),
    )


def _api(raw: Any, path: Path) -> APIConfig:
    if not isinstance(raw, dict):
        msg = f"{path}: api must be a table, like [tool.prodigyqa.api]."
        raise ConfigError(msg)
    unknown = sorted(set(raw) - _API_KEYS)
    if unknown:
        msg = (
            f"{path}: unknown api key(s) {', '.join(unknown)}. "
            f"Valid keys: {', '.join(sorted(_API_KEYS))}."
        )
        raise ConfigError(msg)
    headers = raw.get("headers", {})
    if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
        msg = (
            f"{path}: api.headers must be a table of strings, "
            'like { Authorization = "Bearer ${API_TOKEN}" }.'
        )
        raise ConfigError(msg)
    methods = tuple(
        m.upper() for m in _strings(raw.get("methods", list(SAFE_METHODS)), "api.methods", path)
    )
    examples, max_time = raw.get("examples", 50), raw.get("max_time_s")
    if not isinstance(examples, int) or isinstance(examples, bool) or examples < 1:
        msg = f"{path}: api.examples must be a whole number of at least 1."
        raise ConfigError(msg)
    if max_time is not None and (
        not isinstance(max_time, int | float) or isinstance(max_time, bool) or max_time < 1
    ):
        msg = f"{path}: api.max_time_s must be a number of seconds, at least 1."
        raise ConfigError(msg)
    return APIConfig(
        specs=_strings(raw.get("specs", []), "api.specs", path),
        base_url=str(raw.get("base_url", "")),
        app=str(raw.get("app", "")),
        methods=methods,
        headers=tuple(sorted(headers.items())),
        examples=examples,
        max_time_s=None if max_time is None else float(max_time),
        ignore=tuple(c.upper() for c in _strings(raw.get("ignore", []), "api.ignore", path)),
    )


def _code(raw: Any, path: Path) -> CodeConfig:
    if not isinstance(raw, dict):
        msg = f"{path}: code must be a table, like [tool.prodigyqa.code]."
        raise ConfigError(msg)
    unknown = sorted(set(raw) - _CODE_KEYS)
    if unknown:
        msg = (
            f"{path}: unknown code key(s) {', '.join(unknown)}. "
            f"Valid keys: {', '.join(sorted(_CODE_KEYS))}."
        )
        raise ConfigError(msg)
    values = {key: _strings(raw.get(key, []), f"code.{key}", path) for key in _CODE_KEYS}
    return CodeConfig(**values)


def _number(value: Any, key: str, path: Path) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
        return float(value)
    msg = f"{path}: {key} must be a number of at least 0."
    raise ConfigError(msg)


def _ai(raw: Any, path: Path) -> AIConfig:
    if raw is None:
        return AIConfig()
    if not isinstance(raw, dict):
        msg = f"{path}: ai must be a table, like [tool.prodigyqa.ai]."
        raise ConfigError(msg)
    unknown = sorted(set(raw) - _AI_KEYS)
    if unknown:
        msg = (
            f"{path}: unknown ai key(s) {', '.join(unknown)}. "
            f"Valid keys: {', '.join(sorted(_AI_KEYS))}."
        )
        raise ConfigError(msg)
    prices_raw = raw.get("prices", {})
    if not isinstance(prices_raw, dict):
        msg = (
            f"{path}: ai.prices must be a table of models, like "
            '{ "gpt-5-mini" = { input = 0.25, output = 2.0 } }.'
        )
        raise ConfigError(msg)
    prices = []
    for model, price in prices_raw.items():
        if not isinstance(price, dict) or set(price) != {"input", "output"}:
            msg = (
                f"{path}: ai.prices.{model} must have input and output, in USD per million "
                f"tokens, like {{ input = 0.25, output = 2.0 }}."
            )
            raise ConfigError(msg)
        prices.append(
            ModelPrice(
                model,
                _number(price["input"], f"ai.prices.{model}.input", path),
                _number(price["output"], f"ai.prices.{model}.output", path),
            )
        )
    budget = raw.get("budget_usd")
    tokens = raw.get("tokens_per_test")
    if tokens is not None and (
        not isinstance(tokens, int) or isinstance(tokens, bool) or tokens < 1
    ):
        msg = f"{path}: ai.tokens_per_test must be a whole number of at least 1."
        raise ConfigError(msg)
    if budget is not None and not prices:
        msg = f"{path}: ai.budget_usd needs ai.prices, so prodigyqa knows what each call costs."
        raise ConfigError(msg)
    return AIConfig(
        budget_usd=None if budget is None else _number(budget, "ai.budget_usd", path),
        tokens_per_test=tokens,
        prices=tuple(prices),
        hosts=_strings(raw.get("hosts", []), "ai.hosts", path),
    )


def _crawl(raw: Any, path: Path) -> CrawlConfig:
    if raw is None:
        return CrawlConfig()
    if not isinstance(raw, dict):
        msg = f"{path}: crawl must be a table, like [tool.prodigyqa.crawl]."
        raise ConfigError(msg)
    unknown = sorted(set(raw) - _CRAWL_KEYS)
    if unknown:
        msg = (
            f"{path}: unknown crawl key(s) {', '.join(unknown)}. "
            f"Valid keys: {', '.join(sorted(_CRAWL_KEYS))}."
        )
        raise ConfigError(msg)
    pages = raw.get("max_pages", 25)
    if not isinstance(pages, int) or isinstance(pages, bool) or pages < 1:
        msg = f"{path}: crawl.max_pages must be a whole number of at least 1."
        raise ConfigError(msg)
    external = raw.get("external", True)
    if not isinstance(external, bool):
        msg = f"{path}: crawl.external must be true or false."
        raise ConfigError(msg)
    return CrawlConfig(
        enabled=True,
        max_pages=pages,
        words=_strings(raw.get("words", []), "crawl.words", path),
        exclude=_strings(raw.get("exclude", []), "crawl.exclude", path),
        external=external,
    )


def _selenium(raw: Any, path: Path) -> SeleniumConfig:
    if raw is None:
        return SeleniumConfig()
    if not isinstance(raw, dict):
        msg = f"{path}: selenium must be a table, like [tool.prodigyqa.selenium]."
        raise ConfigError(msg)
    unknown = sorted(set(raw) - _SELENIUM_KEYS)
    if unknown:
        msg = (
            f"{path}: unknown selenium key(s) {', '.join(unknown)}. "
            f"Valid keys: {', '.join(sorted(_SELENIUM_KEYS))}."
        )
        raise ConfigError(msg)
    browser = raw.get("browser", "chrome")
    if browser not in SELENIUM_BROWSERS:
        msg = (
            f"{path}: selenium.browser must be one of {', '.join(SELENIUM_BROWSERS)}, "
            f"got {browser!r}."
        )
        raise ConfigError(msg)
    headless = raw.get("headless", True)
    if not isinstance(headless, bool):
        msg = f"{path}: selenium.headless must be true or false."
        raise ConfigError(msg)
    remote_url = raw.get("remote_url", "")
    if not isinstance(remote_url, str):
        msg = f'{path}: selenium.remote_url must be a URL, like "http://localhost:4444".'
        raise ConfigError(msg)
    timeout = _number(raw.get("timeout_s", 10.0), "selenium.timeout_s", path)
    return SeleniumConfig(
        browser=str(browser), headless=headless, remote_url=remote_url, timeout_s=timeout
    )


def _visual(raw: Any, path: Path) -> VisualConfig:
    if raw is None:
        return VisualConfig()
    if not isinstance(raw, dict):
        msg = f"{path}: visual must be a table, like [tool.prodigyqa.visual]."
        raise ConfigError(msg)
    unknown = sorted(set(raw) - _VISUAL_KEYS)
    if unknown:
        msg = (
            f"{path}: unknown visual key(s) {', '.join(unknown)}. "
            f"Valid keys: {', '.join(sorted(_VISUAL_KEYS))}."
        )
        raise ConfigError(msg)
    baselines = raw.get("baselines", "prodigyqa-baselines")
    if not isinstance(baselines, str) or not baselines:
        msg = f'{path}: visual.baselines must be a directory, like "prodigyqa-baselines".'
        raise ConfigError(msg)
    shares = {}
    for key, default in (("tolerance", 0.001), ("threshold", 0.1)):
        shares[key] = _number(raw.get(key, default), f"visual.{key}", path)
        if shares[key] > 1:
            msg = f"{path}: visual.{key} is a share from 0 to 1, like 0.001; got {shares[key]:g}."
            raise ConfigError(msg)
    return VisualConfig(
        baselines=baselines,
        tolerance=shares["tolerance"],
        threshold=shares["threshold"],
        mask=_strings(raw.get("mask", []), "visual.mask", path),
    )


def _executor(raw: Any, path: Path) -> ExecutorConfig:
    if raw is None:
        return ExecutorConfig()
    if not isinstance(raw, dict):
        msg = f"{path}: executor must be a table, like [tool.prodigyqa.executor]."
        raise ConfigError(msg)
    name = raw.get("name", "")
    if not isinstance(name, str) or not name:
        msg = f'{path}: executor.name must name an executor, like "docker".'
        raise ConfigError(msg)
    timeout = _number(raw.get("timeout_s", 1800.0), "executor.timeout_s", path)
    if timeout <= 0:
        msg = f"{path}: executor.timeout_s must be more than 0."
        raise ConfigError(msg)
    options = tuple(sorted((k, v) for k, v in raw.items() if k not in {"name", "timeout_s"}))
    return ExecutorConfig(name=name, timeout_s=timeout, options=options)


def _data(raw: Any, path: Path) -> tuple[DataPair, ...]:
    example = '[[tool.prodigyqa.data]] with expected = "golden.csv" and actual = "out.csv"'
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list) or not all(isinstance(t, dict) for t in raw):
        msg = f"{path}: data must be a list of tables, like {example}."
        raise ConfigError(msg)
    pairs: list[DataPair] = []
    for number, table in enumerate(raw, start=1):
        unknown = sorted(set(table) - _DATA_KEYS)
        if unknown:
            msg = (
                f"{path}: unknown data key(s) {', '.join(unknown)} in entry {number}. "
                f"Valid keys: {', '.join(sorted(_DATA_KEYS))}."
            )
            raise ConfigError(msg)
        if not isinstance(table.get("expected"), str) or not isinstance(table.get("actual"), str):
            msg = (
                f"{path}: data entry {number} needs expected and actual file paths, like {example}."
            )
            raise ConfigError(msg)
        tolerance = table.get("tolerance", 0.0)
        if not isinstance(tolerance, int | float) or isinstance(tolerance, bool) or tolerance < 0:
            msg = f"{path}: data entry {number}: tolerance must be a number, 0 or more."
            raise ConfigError(msg)
        pairs.append(
            DataPair(
                expected=table["expected"],
                actual=table["actual"],
                key=_strings(table.get("key", []), "data.key", path),
                ignore=_strings(table.get("ignore", []), "data.ignore", path),
                tolerance=float(tolerance),
                sheet=str(table.get("sheet", "")),
            )
        )
    return tuple(pairs)


def load_config(start: Path | None = None) -> Config:
    """Load the nearest config, or the defaults when there is none."""
    path = find_config_file((start or Path.cwd()).resolve())
    if path is None:
        return Config()
    table = _table(path) or {}
    unknown = sorted(set(table) - _KEYS)
    if unknown:
        msg = (
            f"{path}: unknown key(s) {', '.join(unknown)}. Valid keys: {', '.join(sorted(_KEYS))}."
        )
        raise ConfigError(msg)
    profile = table.get("profile", "default")
    if profile not in ("default", "release"):
        msg = f"{path}: profile must be 'default' or 'release', got {profile!r}."
        raise ConfigError(msg)
    raw_thresholds = table.get("thresholds", {})
    if not isinstance(raw_thresholds, dict):
        msg = f"{path}: thresholds must be a table."
        raise ConfigError(msg)
    try:
        thresholds = Thresholds.from_mapping(raw_thresholds)
    except (TypeError, ValueError) as exc:
        msg = f"{path}: {exc}"
        raise ConfigError(msg) from exc
    backend = table.get("backend", "playwright")
    if backend not in BACKENDS:
        msg = f"{path}: backend must be one of {', '.join(BACKENDS)}, got {backend!r}."
        raise ConfigError(msg)
    return Config(
        urls=_strings(table.get("urls", []), "urls", path),
        profile=str(profile),
        report=str(table.get("report", "prodigyqa-report")),
        thresholds=thresholds,
        locators=_strings(table.get("locators", []), "locators", path),
        mcp=_mcp(table.get("mcp", {}), path),
        api=_api(table.get("api", {}), path),
        code=_code(table.get("code", {}), path),
        data=_data(table.get("data", []), path),
        crawl=_crawl(table.get("crawl"), path),
        ai=_ai(table.get("ai"), path),
        backend=str(backend),
        selenium=_selenium(table.get("selenium"), path),
        executor=_executor(table.get("executor"), path),
        visual=_visual(table.get("visual"), path),
        source=path,
    )
