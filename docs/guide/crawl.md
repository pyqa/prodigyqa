---
title: "Crawling a site for broken links and spelling"
description: "Crawl a website from one start page, run accessibility, performance and security checks on every page, then find broken links and spelling mistakes."
---

# Crawling a site

A page can pass every check while the page it links to is gone. Add `--crawl`
and prodigyqa follows the links from your start page to the other pages on
your site, gives each one the full [NFR check](nfr-check.md), then checks
every link and the spelling:

```bash
prodigyqa check https://staging.example.com/docs/ --crawl
```

```text
prodigyqa: failed | 31 checks | 2 need attention
  FAILED   broken-links (https://staging.example.com/docs/): 1 broken link(s) out of 48 followed.
  WARNED   spelling (https://staging.example.com/docs/): 2 word(s) not in the dictionary on 12 page(s).
report: prodigyqa-report/index.html
```

## Which pages it visits

Pages on the same origin as the start page, under its folder: from
`https://example.com/docs/`, it visits `/docs/guide/` but not `/blog/`.
Pages are visited breadth first, up to 25 in all; start pages always count.
Each page gets its own checks in the report, by URL. A linked page that
answers 400 or more gets none: the `broken-links` check reports it instead.

It doesn't read `robots.txt`: you are checking your own site. Use `exclude`
to keep it away from pages that change things, like `/logout` or `/admin/*`.

## Broken links

Every link on every page visited is followed once (pages already visited
aren't fetched again). The `broken-links` check lists each broken link with
the pages it is on.

- A link on your own site that answers 400 or more, or doesn't answer, fails.
- A link to another site that fails only warns: other sites change without
  you. Answers sites give to automated checks (401, 403, 429 and 999) are
  counted as unverified, not broken.

Links are followed with `HEAD`, then `GET` when a server refuses `HEAD`. Up to
300 are followed per run; the message says when there were more.

## Spelling

The `spelling` check reads each page's visible text in its `lang` language
(English when there is none) and warns about words the dictionary doesn't
know, with a suggestion. It never fails a run. It needs the `crawl` extra:

```bash
pip install "prodigyqa[crawl]"
```

To keep the noise down, it skips words with capitals in the middle or digits
(`iPhone`, `API`, `v2`), capitalised words mid-sentence (names), and words
under three letters. Dictionaries cover English, Spanish, French, Portuguese,
German, Italian, Russian, Arabic, Latvian, Basque, Dutch and Persian; pages in
other languages are listed as not checked. English is US English.

Add your product's names and other right words to `words`. Page text is used
only for the check; the report shows the unknown words and where they are.

## Settings

Having the table turns crawling on for the `urls` in the config, like
`--crawl` does on the command line:

```toml
[tool.prodigyqa]
urls = ["https://staging.example.com/docs/"]

[tool.prodigyqa.crawl]
max_pages = 50                    # pages to visit in all (default 25)
words = ["Acme", "words.txt"]     # words to accept, or .txt files of them
exclude = ["/admin/*", "*.pdf"]   # URL or path patterns not to visit or follow
external = false                  # don't follow links to other sites
```

Word files hold one word per line, `#` for comments, relative to the config.
