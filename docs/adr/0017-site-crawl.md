# 0017. Crawl a site through the NFR check, with built-in link and spelling checks

- Status: Accepted
- Date: 2026-11-28

## Context

1.x had `Spider`, a Scrapy spider that listed a site's links, and
`SpellChecker`, which spell-checked a page with pyspellchecker. Both stood
alone: neither checked anything else about the pages, and their output was a
log, not a result. Teams still want to know that nothing on the site links to
a dead page and that the copy has no typos, and they want it from the same
command as everything else.

What we weighed (checked 2026-11-28):

- Scrapy is a framework of its own, with its own process model; prodigyqa
  already loads pages in a real browser for the NFR check, which also sees
  links that scripts add.
- Following links needs only `urllib`, with `HEAD` falling back to `GET`.
- pyspellchecker 0.9.1 is pure Python, MIT, and ships dictionaries for twelve
  languages. Its English dictionary is US English.
- Sites answer automated requests with 401, 403, 429 or 999 when they don't
  serve bots; that says nothing about whether a link works.

## Decision

`prodigyqa check URL --crawl` (or a `[tool.prodigyqa.crawl]` table) walks
from each start page, breadth first, through pages on the same origin under
the start page's folder, up to `max_pages` (25). Every page visited gets the
full NFR check from its one load; while loaded, its links, visible text and
`lang` are read. Then two site-wide checks run:

- `broken-links` (reliability) follows every other link once, eight at a
  time, up to 300. Broken links on the site are serious and fail; on other
  sites they are moderate and warn; the bot-refusal statuses are counted as
  unverified.
- `spelling` (a new `content` category, `gate = false`) warns about up to 50
  unknown words with suggestions. It needs the new `crawl` extra, and is
  skipped with the install line without it.

`exclude` patterns keep the crawl away from pages; `words` accepts names and
word files; `external = false` skips other sites. `robots.txt` isn't read:
the site is the user's own.

## Consequences

- One flag turns a page check into a site check, with the same report.
- Crawling costs a browser load per page; `max_pages` keeps it bounded.
- Only the page's text is spell-checked, not images or attributes, and only
  in languages with a dictionary.
- Link checks run from the machine running prodigyqa, so a link that only
  works inside a network is checked from inside it.
