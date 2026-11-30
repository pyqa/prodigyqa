---
title: "Mock and watch network calls in Playwright and Selenium tests"
description: "Fake slow, failing or custom API responses in pytest page tests and check the calls a page makes, with Playwright routes or Selenium's WebDriver BiDi, and no proxy."
---

# Network calls

A page is only as good as how it copes when its API is slow, down or wrong,
and that is hard to test against a real server. `ui.network` fakes any call
the page makes and records all of them, on Playwright and on Selenium, with
the same code.

## Fake an answer

```python
def test_the_list_copes_with_a_slow_failing_api(ui):
    ui.network.fake("/api/items", status=503, delay=2)
    ui.open("https://shop.example/items")
    ui.expect(ui.find(text="Loading")).to_be_visible()
    ui.expect(ui.find(text="Try again later")).to_be_visible()
```

Set up fakes before you open the page. A fake answers every matching call
until the test ends, without reaching the site:

```python
ui.network.fake("/api/items", json=[{"id": 1, "name": "Pen"}])  # any data you need
ui.network.fake("/api/cart", status=500)                       # a server error
ui.network.fake("**/recommendations*", delay=5)               # a slow call
ui.network.fake("/api/pay", fail=True)                        # a dropped connection
ui.network.fake("/api/items", method="POST", status=201)      # only POSTs
ui.network.fake("/api/token", status=401, times=1)            # just the first call
```

`json=` sends JSON, `body=` sends text or bytes, and `headers=` adds headers.
`fake()` returns the fake: `.used` counts the calls it answered, and `.stop()`
lets later calls through. `ui.network.stop_faking()` stops them all.

When more than one fake matches a call, the newest one answers it. A call to
an API on another site gets the CORS headers the browser needs to accept the
fake answer, and the browser's CORS check before it is answered too.

## Which calls

- `"/api/items"` starts with `/`, so it matches that path on any site.
- `"**/api/items/*"` is a glob for the whole URL: `**` crosses slashes, `*`
  doesn't, and `{items,cart}` matches either.
- `re.compile(r"/items/\d+$")` is a regular expression, searched for in the URL.

The query string is ignored unless your pattern has a `?` in it, so
`"/api/items"` also matches `/api/items?page=2`.

## Watch the calls

Every call the page makes is recorded from the first time a test uses
`ui.network`, so use it before `ui.open()` to see them all:

```python
def test_the_page_loads_without_errors_or_tracking(ui):
    network = ui.network
    ui.open("https://shop.example/")
    assert network.failed() == []          # no failed or 4xx/5xx calls
    assert network.calls("/api/track") == []
```

Each call has `method`, `url`, `status` (None when it failed), `error`,
`faked`, `resource_type` (`fetch`, `xhr`, `script`…) and `ok`.

## Wait for a call

`expect()` waits for the call that the code in its block makes the page send:

```python
def test_saving_sends_the_item(ui):
    ui.open("https://shop.example/items/1")
    with ui.network.expect("/api/items/1", method="PUT") as saved:
        ui.find(role="button", name="Save").click()
    assert saved.value.status == 200
    assert saved.value.json() == {"name": "Pen"}
```

It waits up to 10 seconds after the block (`timeout=` to change it), and
when the call never comes it lists the calls the page made instead.

## On Selenium

On Selenium, `ui.network` uses WebDriver BiDi, which the `ui` fixture turns
on for Chrome, Edge and Firefox, so there is no proxy to install or trust.
Everything above works the same, except that what the page sent (`body` and
`json()`) is only recorded on Playwright.
