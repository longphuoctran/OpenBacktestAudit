// How far the page uses the feature-provenance check. One of:
//   "off"       no feature file can be chosen
//   "findings"  provenance.py runs beside audit.py; failed and unverified trades are listed,
//               and validated P&L is shown as waiting for review
//   "totals"    audit.py --provenance also gives validated P&L; needs pull request #3 in main
// Keep "findings" until pull request #3 has been independently reviewed and merged.
export const PROVENANCE = "findings";
