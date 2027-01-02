// The page. It shows what adapter.py returns and decides nothing about a trade itself.
// Text from a file only ever reaches the page through textContent.
import { PROVENANCE } from "./settings.js";
import { prepare, runAudit, SILENCE, stop } from "./run.js";

const $ = (id) => document.getElementById(id);
const SHOWN = 200; // rows of the trade table; the report always holds all of them
const LIMIT_MB = 50;
let last = null;
let version = "unknown";
let halt = null; // ends the wait for the example files

const money = (x) => (x === null || x === undefined ? "none"
  : (x < 0 ? "−" : x > 0 ? "+" : "") + Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const plain = (x) => x.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const count = (n, one, many = `${one}s`) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function status(text, failed = false) {
  $("status").textContent = text;
  $("status").hidden = !text;
  $("status").classList.toggle("failed", failed);
}

function busy(on) {
  for (const button of [$("example"), $("own").querySelector("button[type=submit]")]) button.disabled = on;
  $("stop").hidden = !on;
}

// ---- Drawing -------------------------------------------------------------------------------

/** Rows that share one scale through zero. Each has a value or a [low, high] span, and its text. */
function bars(target, rows) {
  const values = rows.flatMap((r) => [0, r.value ?? 0, ...(r.span ?? [])]);
  const low = Math.min(...values), high = Math.max(...values), size = high - low || 1;
  const at = (x) => ((x - low) / size) * 100;
  target.replaceChildren(...rows.map((r) => {
    const row = el("div", undefined, `bar ${r.kind ?? ""}`);
    const label = el("div", undefined, "bar-label");
    label.append(el("strong", r.label), el("span", r.note ?? ""));
    const track = el("div", undefined, "track");
    track.setAttribute("aria-hidden", "true");
    const [from, to] = r.span ?? [Math.min(0, r.value ?? 0), Math.max(0, r.value ?? 0)];
    if (r.value !== null) {
      const fill = el("i", undefined, r.span ? "span" : "fill");
      fill.style.left = `${at(from)}%`;
      fill.style.width = `${at(to) - at(from)}%`;
      track.append(fill);
      if (r.span) {
        const dot = el("i", undefined, "dot");
        dot.style.left = `${at(r.value)}%`;
        track.append(dot);
      }
    }
    const zero = el("i", undefined, "zero");
    zero.style.left = `${at(0)}%`;
    track.append(zero);
    row.append(label, track, el("div", r.text, "bar-value"));
    return row;
  }));
}

function table(target, head, rows) {
  const top = el("tr");
  top.append(...head.map((text) => { const th = el("th", text); th.scope = "col"; return th; }));
  target.replaceChildren(el("thead"), el("tbody"));
  target.tHead.append(top);
  target.tBodies[0].append(...rows.map(([name, ...cells]) => {
    const tr = el("tr");
    const th = el("th", name);
    th.scope = "row";
    tr.append(th, ...cells.map((text) => el("td", text)));
    return tr;
  }));
}

function facts(target, rows) {
  target.replaceChildren(...rows.flatMap(([label, value, bad]) =>
    [el("dt", label), el("dd", value, bad ? "bad" : "")]));
}

// ---- Sections ------------------------------------------------------------------------------

function showProfit(view) {
  const { original, split, input, counts } = view;
  const left = view.rows_excluded;
  $("answer-title").textContent = split
    ? `${money(split.validated.net_pnl)} of the ${money(original.net_pnl)} profit and loss is validated`
    : `${money(original.net_pnl)} from ${count(original.valid_trades, "trade")}, ${view.checked ? "before the feature check" : "none of them validated"}`;
  $("answer-sub").textContent = split
    ? `${count(split.validated.valid_trades, "trade")} passed every check. ${count(split.failed.trades, "trade")} failed, `
      + `${split.unverified.trades} could not be verified, and ${count(left, "row was", "rows were")} left out before that.`
    : view.checked
      ? `${count(counts.failed, "trade")} failed the feature check and ${counts.unverified} could not be verified. They are still in this total. `
        + `${count(left, "row was", "rows were")} left out of it by the trade-file checks.`
      : `${count(left, "row was", "rows were")} left out by the trade-file checks. `
        + "Without a feature file, no trade can be validated.";
  const some = `as stated on ${input.reported_rows < input.rows ? `${input.reported_rows} of ` : "all "}${count(input.rows, "row")}`;
  const rows = [
    { label: "Reported in your file", kind: "soft", value: input.reported_total,
      note: input.reported_total === null ? "no reported_net amounts in the file" : some,
      text: input.reported_total === null ? "not given" : money(input.reported_total) },
    { label: "Original", value: original.net_pnl, text: money(original.net_pnl),
      note: `recalculated, ${count(original.valid_trades, "readable trade")}` },
  ];
  if (split) {
    rows.push(
      { label: "of which failed", kind: "bad part", value: split.failed.net_pnl, text: money(split.failed.net_pnl), note: count(split.failed.trades, "trade") },
      { label: "of which unverified", kind: "warn part", value: split.unverified.net_pnl, text: money(split.unverified.net_pnl), note: count(split.unverified.trades, "trade") },
      { label: "Validated", kind: "good", value: split.validated.net_pnl, text: money(split.validated.net_pnl), note: count(split.validated.valid_trades, "trade") });
  } else {
    rows.push({ label: "Validated", value: null, text: view.checked ? "in review" : "none",
      note: view.checked ? "this total waits for an independent review" : "needs a feature file" });
  }
  bars($("pnl"), rows);
  $("pnl-note").textContent = "Reported adds up the reported_net column as it stands, repeated and faulty rows included. "
    + "Original is worked out again from prices, quantity and fees, without the rows that have errors. "
    + "Validated keeps only trades whose declared inputs were all available in time. It is not a corrected result: "
    + "fix the rule and run the backtest again."
    + (input.reported_unreadable ? ` ${count(input.reported_unreadable, "reported amount")} could not be read.` : "");
}

const STATUS = {
  excluded: ["✕", "Left out", "Error in the trade file, so it is in no total"],
  failed: ["✕", "Failed", "An input was not available in time, or its record is wrong"],
  unverified: ["?", "Unverified", "No inputs are declared"],
  unmatched: ["?", "No such trade", "This feature row has no trade ID, or one that is not in the trade file"],
  warning: ["!", "Warning", "Counted, but look at it"],
};

function showTrades(view, only = null) {
  const wanted = view.trades.filter((t) => !only || t.status === only);
  const rest = view.features_given ? 0 : view.original.valid_trades;
  $("trades-sum").textContent = !view.input.rows ? "The trade file has column names but no trades." : (view.trades.length ? `${count(view.trades.length, "trade has", "trades have")} something to look at. `
    : "No faults found in the declared times, prices and amounts. ")
    + (rest ? `All ${count(rest, "trade")} in the original total ${rest === 1 ? "is" : "are"} unverified, because no feature file was given.` : "");
  const present = Object.keys(STATUS).filter((name) => view.counts[name]);
  $("filters").replaceChildren(...(present.length < 2 ? [] : [null, ...present]).map((name) => {
    const button = el("button", name ? `${STATUS[name][1]} ${view.counts[name]}` : `All ${view.trades.length}`);
    button.type = "button";
    button.setAttribute("aria-pressed", String(name === only));
    button.onclick = () => showTrades(view, name);
    return button;
  }));
  $("trade-table").hidden = !view.trades.length;
  $("trade-table").tBodies[0].replaceChildren(...wanted.slice(0, SHOWN).map((t) => {
    const tr = el("tr");
    const id = el("th");
    id.scope = "row";
    id.append(el("bdi", t.id || "(no ID)"));
    if (t.rows.length) id.append(el("small", `row ${t.rows.join(", ")}`));
    const state = el("td");
    const [icon, label, title] = STATUS[t.status];
    const badge = el("span", `${icon} ${label}`, `badge ${t.status}`);
    badge.title = title;
    state.append(badge);
    const why = el("td");
    why.append(...t.reasons.map((r) => {
      const p = el("p", r.plain + " ");
      if (r.feature) p.append("Input: ", el("bdi", r.feature), ". ");
      if (r.detail) p.append("(", el("bdi", r.detail), ") ");
      p.append(el("code", r.code));
      if (r.file === "features") p.append(el("small", ` feature file row ${r.rows.join(", ")}`));
      return p;
    }));
    tr.append(id, state, why);
    return tr;
  }));
  $("trade-more").textContent = wanted.length > SHOWN
    ? `The first ${SHOWN} of ${wanted.length} are shown. The report has all of them.` : "";
}

function showChecks(view, limits) {
  const { sections, input } = view;
  const counts = { ...view.original.finding_counts };
  const more = (view.split ?? view.checked)?.finding_counts ?? {};
  const n = (code) => (counts[code] ?? 0) + (code === "FUTURE_DATA" ? 0 : more[code] ?? 0);
  const checked = view.features_given;
  facts($("future"), [
    ["Trades with a timing violation", sections.lookahead, sections.lookahead],
    ["Trades that used an unfinished candle, or have a doubtful one", checked ? sections.candles : "not checked", checked && sections.candles],
    ["Inputs that arrived after the signal", checked ? n("FUTURE_FEATURE") : "not checked", checked && n("FUTURE_FEATURE")],
    ["Entries before their own signal", n("EARLY_ENTRY"), n("EARLY_ENTRY")],
  ]);
  facts($("fills"), [
    ["Prices better than the quote", n("OPTIMISTIC_FILL"), n("OPTIMISTIC_FILL")],
    ["Quotes with the bid above the ask", n("CROSSED_QUOTE"), n("CROSSED_QUOTE")],
    ["Quotes with one side missing", n("INCOMPLETE_QUOTE"), n("INCOMPLETE_QUOTE")],
    ["Prices without any quote, so not checked", `${input.prices_without_quote} of ${input.prices}`, input.prices_without_quote],
  ]);
  $("future-limit").textContent = limits.future;
  $("fills-limit").textContent = limits.fills;
}

function showFees(view) {
  const both = view.validated_fees;
  const main = view.fees;
  if (!main) {
    $("fees").replaceChildren();
    $("fees-note").textContent = "No trades are left to test.";
    return;
  }
  table($("fees"), ["Fees", "Original net", ...(both ? ["Validated net"] : [])],
    main.levels.map((x, i) => [x.times === 1 ? "As stated" : `${x.times} times`, money(x.net), ...(both ? [money(both.levels[i].net)] : [])]));
  const line = (name, f) => (f?.break_even ? `${name} profit is gone when fees reach ${plain(f.break_even)} times the stated ones. ` : "");
  $("fees-note").textContent = line("The original", main) + line("The validated", both)
    + `Stated fees add up to ${plain(main.fees)}.`;
}

function showPerformance(view) {
  const { original, split } = view;
  const columns = [["Original", original, original.day_bootstrap],
    ...(split ? [["Validated", split.validated, split.day_bootstrap?.validated]] : [])];
  const row = (label, get) => [label, ...columns.map(([, totals]) => (totals.valid_trades ? get(totals) : "none"))];
  table($("perf"), ["", ...columns.map(([name]) => name)], [
    row("Win rate", (t) => `${(t.win_rate * 100).toFixed(1)}% (${t.wins} of ${t.valid_trades})`),
    row("Largest closed-trade drawdown", (t) => plain(t.closed_trade_drawdown)),
    row("Worst trade", (t) => money(t.worst_trade)),
    row(`Net without the best ${original.without_best_n}`, (t) => money(t.without_best_net)),
  ]);
  const spans = [];
  for (const [key, label] of [["mean_net_per_trade", "per trade"], ["mean_net_per_day", "per day"]]) {
    for (const [name, , boot] of columns) {
      const span = boot?.[`${key}_interval`];
      if (span) spans.push({ label: `${name} ${label}`, value: boot[key], span, kind: name === "Validated" ? "good" : "",
        note: `average ${money(boot[key])}`, text: `${money(span[0])} to ${money(span[1])}` });
    }
  }
  bars($("intervals"), spans);
  const boot = original.day_bootstrap;
  const level = `${Math.round(boot.confidence * 100)}%`;
  $("intervals-note").textContent = (spans.length
    ? `Each bar is the ${level} interval for the average, from ${boot.resamples.toLocaleString("en-US")} random redraws of whole trading days. `
      + "A bar that crosses zero means that this file alone does not rule out an average of zero. "
    : "There are too few trading days for an interval. ")
    + columns.flatMap(([name, , b]) => (b?.warnings ?? []).map((w) => `${name}: ${w}`)).join(" ");
}

function show(answer) {
  const { view, limits, commands } = answer;
  last = answer;
  showProfit(view);
  showTrades(view);
  showChecks(view, limits);
  showFees(view);
  showPerformance(view);
  $("commands").textContent = commands.join("\n");
  $("version").textContent = `Program version ${version}. Fingerprint of the trade file (SHA-256): ${view.original.sha256}`;
  $("limits").replaceChildren(...view.limitations.map((text) => el("li", text)));
  $("answer").hidden = false;
  $("answer-title").focus();
}

// ---- Actions -------------------------------------------------------------------------------

async function check(trades, features) {
  busy(true);
  $("answer").hidden = true;
  last = null;
  try {
    const { answer } = await runAudit({
      trades, features: features ?? null, version, made_at: new Date().toISOString(),
      names: { "trades.csv": trades.name, "features.csv": features?.name ?? "features.csv" },
      options: { mode: PROVENANCE, drop_best: Number($("best").value), bootstrap: Number($("redraws").value),
        confidence: Number($("confidence").value), seed: Number($("seed").value), day_timezone: $("zone").value },
    }, status);
    if (answer.view.error) {
      status(`This file could not be checked. ${answer.view.error}`, true);
    } else {
      status("");
      show(answer);
    }
  } catch (error) {
    if (error.message !== "stopped") status(`Something went wrong: ${error.message}`, true);
  }
  busy(false);
}

async function example(name, signal) {
  const answer = await fetch(`examples/${name}`, { signal }).catch(() => null);
  const data = answer?.ok && await answer.blob().catch(() => null);
  if (!data) throw new Error(`could not load ${name}. Check your connection and try again.`);
  return new File([data], name, { type: "text/csv" });
}

$("example").onclick = async () => {
  busy(true);
  $("answer").hidden = true;
  last = null;
  status("Loading the synthetic example");
  const download = new AbortController();
  const halted = new Promise((_, reject) => { halt = (why) => reject(new Error(why)); });
  const clock = setTimeout(() => halt(`the example did not arrive within ${SILENCE} seconds. Check your connection and try again.`), SILENCE * 1000);
  const names = ["try_page_trades.csv", ...(PROVENANCE === "off" ? [] : ["try_page_features.csv"])];
  let files = null;
  try {
    files = await Promise.race([halted, Promise.all(names.map((name) => example(name, download.signal)))]);
  } catch (error) {
    download.abort();
    if (error.message !== "stopped") status(`Something went wrong: ${error.message}`, true);
  }
  clearTimeout(clock);
  halt = null;
  if (files) await check(...files);
  else busy(false);
};

$("own").onsubmit = (event) => {
  event.preventDefault();
  const [trades, features] = [$("trades").files[0], $("features").files[0]];
  if ([trades, features].some((f) => f && f.size > LIMIT_MB * 1e6)) {
    status(`This page takes files up to ${LIMIT_MB} MB. Larger ones work with the command line.`, true);
    return;
  }
  check(trades, features);
};

$("stop").onclick = () => {
  halt?.("stopped");
  stop();
  status("Stopped.");
};

function save(text, name, type) {
  const link = el("a");
  link.href = URL.createObjectURL(new Blob([text], { type }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

$("save-report").onclick = () => save(last.report, "openbacktestaudit-report.txt", "text/plain;charset=utf-8");
$("save-data").onclick = () => save(JSON.stringify({ version, ...last.view }, null, 2), "openbacktestaudit-data.json", "application/json");

if (PROVENANCE === "off") $("features-field").hidden = true;
fetch("version.json").then((r) => r.json()).then((v) => { version = v.commit; }).catch(() => {});
prepare().catch(() => {}); // Load Python early. A failure shows when a file is checked.
