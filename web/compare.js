// Compares two parsed JSON values. Returns how many values were compared and what differs.
export function compare(expected, actual, path = "") {
  if (typeof expected === "number" && typeof actual === "number") {
    const same = Number.isInteger(expected) && Number.isInteger(actual)
      ? expected === actual : Math.abs(expected - actual) <= 1e-9 * Math.max(1, Math.abs(expected));
    return { values: 1, differences: same ? [] : [`${path}: ${expected} and ${actual}`] };
  }
  if (expected && actual && typeof expected === "object" && typeof actual === "object"
      && Array.isArray(expected) === Array.isArray(actual)) {
    const keys = [...new Set([...Object.keys(expected), ...Object.keys(actual)])];
    const parts = keys.map((key) => compare(expected[key], actual[key], `${path}/${key}`));
    return { values: parts.reduce((n, p) => n + p.values, 0), differences: parts.flatMap((p) => p.differences) };
  }
  return { values: 1, differences: expected === actual ? [] : [`${path}: ${JSON.stringify(expected)} and ${JSON.stringify(actual)}`] };
}

/** One case from expected.json against the view that adapter.run returned. */
export function compareCase(wanted, view) {
  const total = { values: 0, differences: [], identical: true };
  if (wanted.runs.length !== view.runs.length) total.differences.push("a different number of programs ran");
  wanted.runs.forEach((cli, i) => {
    const page = view.runs[i];
    if (!page) return;
    const parsed = (text) => (text ? JSON.parse(text) : null);
    const part = compare({ code: cli.code, out: parsed(cli.out) }, { code: page.code, out: parsed(page.out) });
    total.values += part.values;
    total.differences.push(...part.differences);
    total.identical &&= cli.out === page.out;
  });
  return total;
}
