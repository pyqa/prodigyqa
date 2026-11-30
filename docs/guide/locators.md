---
title: "Locator files for browser tests"
description: "Name page elements once in a TOML, JSON, YAML, CSV or Excel locator file and use the names in Playwright or Selenium tests, so a changed page means one edit."
---

# Locator files

Name each element once, in a file, and use the name in tests. A changed page
then means one edit.

```toml
# locators.toml
[login]
email = { label = "Email" }
submit = { role = "button", name = "Sign in" }

[cart]
badge = { test_id = "cart" }
```

```toml
# pyproject.toml
[tool.prodigyqa]
locators = ["locators.toml"]
```

```python
def test_sign_in(ui):
    ui.open("https://shop.example/login")
    ui["login.email"].fill("me@example.com")
    ui["login.submit"].click()
```

A typo gets a suggestion: `No locator named 'login.emial'. Did you mean 'login.email'?`

## Formats

| Format | Needs | Shape |
| --- | --- | --- |
| TOML, JSON | nothing | nested tables; groups become dotted names |
| YAML | `prodigyqa[yaml]` | the same nesting |
| CSV, Excel (`.xlsx`) | nothing for CSV, `prodigyqa[excel]` for Excel | columns `name, by, value, accessible_name, exact` |

## Entries

Each entry gives one way to find the element: a 2.0 strategy (`role` with
`name`, `label`, `placeholder`, `text`, `test_id`, `css`, `xpath`), or the
classic `by` and `value` pair so existing object repositories move over as
they are:

```toml
email = { by = "ID", value = "email" }           # Selenium names work, matched exactly
menu = { by = "CLASS_NAME", value = "menu" }
save = { by = "role", value = "button", name = "Save" }
short = "css=#cart"                              # strategy=value as a string
```

## Duplicates are errors, not guesses

prodigyqa stops before any test runs, and says where, when:

- a name is defined twice, in one file or in two files;
- an entry mixes two ways to find an element, such as `by` and `role`;
- `value` and `locatorvalue` disagree.

`value` without `by` means `by = "ID"`, as in 1.x, so `{ value = "email" }`
and `{ by = "ID", value = "email" }` are the same element. Different names for
the same element load, and the run ends with one line naming them so you can
keep one.
