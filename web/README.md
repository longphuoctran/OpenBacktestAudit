# The "Try OpenBacktestAudit" page

The page runs `audit.py`, `bootstrap.py` and `provenance.py` unchanged, in Python compiled for the browser ([Pyodide](https://pyodide.org)). `adapter.py` calls their command line `main()` and arranges what they print. It contains no check of its own.

## Where each number comes from

| On the page | Source |
|---|---|
| Reported in your file | Sum of the `reported_net` column over all rows, repeated and faulty ones included. Not checked. Shows "not given" if no row has an amount, and says how many rows do. |
| Original | `net_pnl` of `audit.py`: recalculated, without rows that have errors and without repeated IDs |
| Failed, unverified, validated P&L | `audit.py --provenance`. Shown only when the switch below says so. |
| Trades and reasons | The findings of `audit.py` and `provenance.py`, each with its code |
| Fees at 1 and 2 times | `net_pnl` and `double_fee_net` of `audit.py`. Other levels lie on the line through these two. |
| Win rate, drawdown, best trades left out, intervals | `audit.py` |
| Prices without any quote | Counted by `adapter.py`, because `audit.py` skips them without a finding |

Without a feature file no trade is called validated.

## Provenance switch

`settings.js` has one switch, `PROVENANCE`:

- `"off"`: no feature file can be chosen.
- `"findings"`: `provenance.py` lists failed and unverified trades. Validated P&L is shown as waiting for review.
- `"totals"` (now): `audit.py --provenance` also gives validated P&L. The build stops if `audit.py` does not have that option.

To hide validated P&L again, change it back to `"findings"`.

## What the page loads

Only files from its own site: about 14 MB, most of it Pyodide. `build.py` downloads Pyodide and the time zone data at fixed versions and refuses them if their SHA-256 differs, so visitors contact no other site and no large files are kept in this repository. The host still sees a visitor's IP address, like any website.

Three things keep files on the visitor's computer:

1. No code sends them. They go from the file picker to a worker in the same tab.
2. The page's Content-Security-Policy makes the browser refuse connections to any other site. The worker is started from a blob, so the policy covers it too.
3. The worker removes its network functions after loading and before it takes a file.

`THIRD_PARTY.txt` lists the other software in those files, and `licenses/` holds the full license texts. The build copies both to the site. Changing the Pyodide or time zone version means checking that list again.

Nothing is stored: no cookies, no local storage, no analytics.

## When loading goes wrong

Loading starts when the page opens, and its text shows how many megabytes have arrived. If a file is missing or its download breaks off, the page names the file. If nothing at all arrives for 60 seconds, it gives up (`SILENCE` in `run.js`). A slow download may take longer, as long as data keeps coming. After a failure or **Stop**, nothing keeps running, and pressing the button again starts afresh.

The limit sees data from every file except the program files (`.js` and `.mjs`), which the browser loads by itself. Each of those has to arrive within the 60 seconds. The largest is 1.25 MB before compression.

## Checks

- `python3 -m unittest discover -s tests`: the adapter against the command line, and the page's rules.
- `node web/check_node.mjs`: twelve synthetic files through the page's Python, compared value by value with the command line.
- `node web/check_load.mjs`: the time limit, Stop, retry and clean-up in `run.js`, with a stand-in network and clock.
- `node web/check_browser.cjs` on the built site: the same and more in Chromium, with slow, missing, interrupted and silent downloads. Needs Playwright.
- `selfcheck.html` on the built site: the same comparison in a real browser, and a count of the network requests made meanwhile.

The first three run on GitHub for every pull request (`.github/workflows/checks.yml`). That workflow can only read the code and publishes nothing. Run the fourth after changing how the page loads. The last needs a person, before each release:

1. Run `python3 web/build.py`, then `python3 -m http.server --directory _site`.
2. Open `http://localhost:8000/selfcheck.html` in Chrome and in Safari, and press **Run the comparison**. The result to look for is "All 12 files agree with the command line" and "0 network requests".
3. Open `http://localhost:8000`, press **Load the synthetic example** and download the report. Page and report should both say +537.80 from 55 trades.
4. On a phone in the same Wi-Fi, repeat steps 2 and 3 with the computer's own address in place of `localhost`, such as `http://192.168.1.20:8000`. Stop the server afterwards with Ctrl+C, because anyone in that network can open it.

## Publishing

Nothing is published automatically. In the repository's Settings, under Pages, choose "GitHub Actions" as the source. Then start the "Publish the try page" workflow by hand from the Actions tab. It runs the tests and the comparison first and stops if either fails.

## Limits

- The checks read declared times and quotes. They cannot show that a fill was legitimate or find future data that the files do not declare.
- Files over 50 MB are refused. Use the command line for those.
- Browsers need WebAssembly and module workers. By their published feature lists that is Chrome 80, Safari 15, Firefox 114 or later.

`examples/try_page_*.csv` and `web/cases/` are synthetic. `make_example.py` writes the first two from a seeded random generator, with one fault of each kind planted.
