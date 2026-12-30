# Contributing
Use a new branch and tests for behavior changes. Include a minimal, synthetic reproduction in bug reports. Never submit private or restricted data, credentials, or real-account logs. Distinguish tested results from hypotheses. Document assumptions and backward-incompatible changes.

GitHub runs the tests on every pull request, on Python 3.10 to 3.14, and checks that the browser page builds and still matches the command line. To run the same checks first:

```sh
python3 -m unittest discover -s tests
python3 web/build.py && node web/check_node.mjs   # needs Node 20 or later
```
