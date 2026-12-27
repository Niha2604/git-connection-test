"use strict";

const form = document.getElementById("form");
const segmentsBox = document.getElementById("segments");
const dateInput = document.getElementById("date");
const submit = document.getElementById("submit");
const message = document.getElementById("message");
const resultBox = document.getElementById("result");

const TIMEOUT_MS = 60000; // The first local Lambda start can be slow.
const VEHICLE = { "4x2": "4×2", "4x4": "4×4" };
const EFFECT = {
  not_allowed: "Not allowed",
  conditional: "Only with conditions",
  reported_open: "Reported open",
  not_stated: "Vehicle not mentioned",
};
const STATE = {
  covers_date: "Covers your date",
  validity_not_stated: "No end date given",
  expired: "Expired",
  starts_later: "Not yet in effect on your date",
  older_report: "Earlier report, end not known",
  superseded: "Replaced by a later notice",
};
const REASON = {
  validity_not_stated: "At least one source gives no validity period, so it may be out of date.",
  may_have_changed_during_day: "Some sources may describe different times on the same day.",
  overlapping_orders: "Two dated orders overlap and say different things.",
};
const CURRENT = ["covers_date", "validity_not_stated"];
let latestRequest = 0;

// All text goes in through textContent, so notice text can never run as code.
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function formatDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" })
    .format(new Date(Date.UTC(y, m - 1, d)));
}

function formatTime(iso) {
  return new Intl.DateTimeFormat("en-IN", { dateStyle: "long", timeStyle: "short", timeZone: "Asia/Kolkata" })
    .format(new Date(iso)) + " IST";
}

function todayInIndia() {
  return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: "Asia/Kolkata" })
    .format(new Date());
}

async function getJson(url) {
  let response;
  try {
    response = await fetch(url, { signal: AbortSignal.timeout(TIMEOUT_MS) });
  } catch {
    throw new Error("Could not reach WinterRoute. Check that it is running, then try again.");
  }
  let body;
  try {
    body = await response.json();
  } catch {
    throw new Error("WinterRoute sent an unreadable answer. Try again.");
  }
  if (!response.ok) throw new Error(body?.error?.message || "Something went wrong. Try again.");
  return body;
}

function stateText(n) {
  return n.kind === "day_report" && n.state === "starts_later" ? "Describes a later day" : STATE[n.state];
}

function validity(n) {
  if (n.kind === "day_report") return `${formatDate(n.observed_on)} only`;
  if (n.valid_from && n.valid_until) return `${formatDate(n.valid_from)} to ${formatDate(n.valid_until)}`;
  if (n.valid_from) return `From ${formatDate(n.valid_from)}, no end date given`;
  if (n.valid_until) return `Until ${formatDate(n.valid_until)}, no start date given`;
  return "Not stated by the source";
}

function card(n) {
  const box = el("article", "", "card");
  box.append(el("span", EFFECT[n.effect], `badge ${n.effect}`), el("span", stateText(n), "state"));
  if (n.effect !== "reported_open") box.append(el("p", "For: " + n.applies_to, "applies"));
  box.append(el("h4", n.title), el("p", n.summary));
  if (n.condition) box.append(el("p", `Condition: ${n.condition}`));
  if (n.time_note) box.append(el("p", `Timing: ${n.time_note}`));
  if (n.uncertainty) box.append(el("p", `Uncertain: ${n.uncertainty}`, "flag"));
  const quote = el("blockquote", `“${n.excerpt}”`);
  if (/[\u0900-\u097F]/.test(n.excerpt)) quote.lang = "hi";
  box.append(quote);

  const list = el("dl");
  const row = (name, value) => list.append(el("dt", name), el("dd", value));
  row("Source", `${n.source_name} (${n.source_type === "official" ? "official" : "news report"})`);
  row("Applies to", n.applies_to);
  row(n.kind === "standing_page" ? "Page updated" : "Published", n.published_on ? formatDate(n.published_on) : "Not stated by the source");
  row(n.kind === "day_report" ? "Describes" : "Valid", validity(n));
  if (n.listed_until) row("Listed online until", formatDate(n.listed_until));
  row("Last checked", formatTime(n.last_checked_at));
  box.append(list);

  if (n.source_url.startsWith("https://")) {
    const link = el("a", "Open the source");
    link.href = n.source_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    box.append(link);
  }
  return box;
}

function uncertainText(r, vehicle) {
  if (r.dataset.notice_count === 0) {
    return "No notices have been entered yet, so WinterRoute cannot tell you anything about this road.";
  }
  if (r.restriction_ids.length || r.last_known_restriction_ids.length) {
    return `A restriction for a ${vehicle} was reported, but no source confirms whether it applies on your date.`;
  }
  if (!r.notices.some((n) => CURRENT.includes(n.state))) {
    return "No notice entered here covers your date, so WinterRoute does not know whether a restriction applies.";
  }
  return "The recorded sources do not give a clear, dated answer for this vehicle.";
}

function headline(r) {
  const vehicle = VEHICLE[r.vehicle];
  const restricted = r.restriction_ids.length > 0;
  switch (r.result) {
    case "restriction_found":
      return [`Restriction found for a ${vehicle}`, "At least one notice that covers your date stops this vehicle, or allows it only under the conditions shown. Check who each notice applies to."];
    case "sources_conflict":
      return ["Sources disagree", restricted
        ? `At least one source restricts a ${vehicle}. Treat the restriction as in force until the police tell you otherwise.`
        : "The sources do not say the same thing about this vehicle."];
    case "uncertain":
      return ["Uncertain", uncertainText(r, vehicle)];
    default:
      return ["No restriction recorded", "None of the notices entered here restricts this vehicle on your date."];
  }
}

function render(r) {
  const [title, text] = headline(r);
  const stone = el("div", "", `stone ${r.result}${r.restriction_ids.length ? " has-restriction" : ""}`);
  const heading = el("h2", title);
  heading.tabIndex = -1;
  const body = el("div", "", "stone-body");
  body.append(heading, el("p", text));
  if (r.conflicts.length) {
    const box = el("div", "", "disagree");
    if (r.result !== "sources_conflict") box.append(el("strong", "Not every source agrees."));
    for (const reason of new Set(r.conflicts.map((c) => c.reason))) box.append(el("p", REASON[reason]));
    body.append(box);
  }
  body.append(el("p", "This result covers one segment only. Check every segment of your journey.", "segment-warning"));
  body.append(el("p", "This does not tell you the road is open or safe.", "caution"));
  stone.append(el("div", `${r.segment_name}, ${formatDate(r.travel_date)}, ${VEHICLE[r.vehicle]}`, "stone-cap"), body);

  const current = r.notices.filter((n) => CURRENT.includes(n.state));
  // The last known restriction explains an uncertain result, so it is never folded away.
  const lastKnown = r.notices.filter((n) => r.last_known_restriction_ids.includes(n.id));
  const others = r.notices.filter((n) => !current.includes(n) && !lastKnown.includes(n));
  const weight = { not_allowed: 0, conditional: 1, not_stated: 2, reported_open: 3 };
  current.sort((a, b) => weight[a.effect] - weight[b.effect]);

  const parts = [stone];
  if (lastKnown.length) parts.push(el("h3", "Last known restriction"), ...lastKnown.map(card));
  if (current.length) parts.push(el("h3", "What each source says"), ...current.map(card));
  if (others.length) {
    const details = el("details");
    details.append(el("summary", `Notices for other dates (${others.length})`), ...others.map(card));
    parts.push(details);
  }
  resultBox.replaceChildren(...parts);
  heading.focus({ preventScroll: true });
  stone.scrollIntoView({ block: "nearest" });
}

function clearResult() {
  latestRequest += 1; // An answer for the old choices must not appear now.
  message.textContent = "";
  submit.disabled = !form.elements.segment;
  submit.textContent = "Check notices";
  resultBox.replaceChildren(el("p", "Choose a segment, date and vehicle to see what each source says.", "empty"));
}

form.addEventListener("change", clearResult);
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  message.textContent = "";
  if (!dateInput.value) {
    message.textContent = "Choose a travel date.";
    dateInput.focus();
    return;
  }
  const request = ++latestRequest;
  const query = new URLSearchParams(new FormData(form));
  submit.disabled = true;
  submit.textContent = "Checking…";
  try {
    const result = await getJson(`/api/check?${query}`);
    if (request === latestRequest) render(result);
  } catch (error) {
    if (request === latestRequest) {
      resultBox.replaceChildren(el("p", "No result. This is not the same as no restriction.", "empty"));
      message.textContent = error.message;
    }
  } finally {
    if (request === latestRequest) {
      submit.disabled = false;
      submit.textContent = "Check notices";
    }
  }
});

async function start() {
  dateInput.value = todayInIndia();
  try {
    const { segments } = await getJson("/api/segments");
    segmentsBox.replaceChildren(...segments.map((s, i) => {
      const label = el("label");
      const input = el("input");
      input.type = "radio";
      input.name = "segment";
      input.value = s.id;
      input.checked = i === 0;
      label.append(input, s.name);
      return label;
    }));
    submit.disabled = false;
  } catch (error) {
    segmentsBox.replaceChildren(el("p", "Road segments could not be loaded.", "hint"));
    message.textContent = `${error.message} Then reload this page.`;
  }
}

start();
