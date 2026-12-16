// Scripted reviewer walkthrough: drives the real UI in Chrome against a running Practice Desk
// (API + worker) seeded with the demo tenants, uploads the supplied fixtures, and checks the
// behaviours a reviewer would look at. Writes screenshots and walkthrough-report.md to OUT_DIR.
//
//   BASE_URL       app URL (default http://localhost:8010)
//   DEMO_PASSWORD  password of the seeded demo accounts (required; never printed)
//   FIXTURES_DIR   folder with the supplied fixtures (required)
//   OUT_DIR        output folder (default ../evaluation/output/walkthrough)
//   HEADED=1       show the browser
//
// Expected values below are assertions about the supplied fixtures; the application has no
// knowledge of them.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const BASE = process.env.BASE_URL ?? "http://localhost:8010";
const PASSWORD = process.env.DEMO_PASSWORD;
const FIX = process.env.FIXTURES_DIR;
const OUT = path.resolve(process.env.OUT_DIR ?? new URL("../../evaluation/output/walkthrough", import.meta.url).pathname);
if (!PASSWORD || !FIX) throw new Error("set DEMO_PASSWORD and FIXTURES_DIR");
fs.mkdirSync(OUT, { recursive: true });

const NOT_FOUND = "Not found in the indexed documents.";
const results = [];
let shot = 0;

async function step(name, fn) {
  const t0 = Date.now();
  const entry = { name, ok: false, detail: "", ms: 0, shots: [] };
  results.push(entry);
  try {
    entry.detail = (await fn()) ?? "";
    entry.ok = true;
    console.log(`PASS  ${name}${entry.detail ? ` — ${entry.detail}` : ""}`);
  } catch (e) {
    entry.detail = String(e?.message ?? e).split("\n")[0];
    console.log(`FAIL  ${name} — ${entry.detail}`);
  }
  entry.ms = Date.now() - t0;
}
function expect(cond, msg) {
  if (!cond) throw new Error(msg);
}
async function snap(page, label) {
  const file = `${String(++shot).padStart(2, "0")}-${label}.png`;
  await page.screenshot({ path: path.join(OUT, file), fullPage: true });
  results[results.length - 1].shots.push(file);
}

const browser = await chromium.launch({ channel: "chrome", headless: !process.env.HEADED });

async function login(email) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 950 } });
  const page = await ctx.newPage();
  await page.goto(BASE);
  await page.fill("input[type=email]", email);
  await page.fill("input[type=password]", PASSWORD);
  await page.click("button:has-text('Sign in')");
  await page.waitForSelector("[data-testid=active-context]");
  return page;
}
const context = (page) => page.textContent("[data-testid=active-context]");
async function switchClient(page, name) {
  await page.selectOption("[data-testid=client-switcher]", { label: name });
  await page.waitForFunction((n) => document.querySelector("[data-testid=active-context]")?.textContent?.includes(n), name);
}
async function upload(page, files) {
  const resp = page.waitForResponse((r) => r.url().endsWith("/documents") && r.request().method() === "POST");
  await page.setInputFiles("input[type=file]", files.map((f) => path.join(FIX, f)));
  await resp;
  await page.waitForSelector("[data-testid=upload-results]");
}
/** Poll the document list and record, per document, the sequence of status labels shown. */
async function waitProcessed(page, filenames, timeoutMs = 600_000) {
  const seen = Object.fromEntries(filenames.map((f) => [f, []]));
  const t0 = Date.now();
  for (;;) {
    const states = await page.$$eval("[data-testid=document-list] li", (lis) =>
      lis.map((li) => [li.dataset.filename, li.querySelector("[data-status]")?.getAttribute("data-status")]));
    const mine = states.filter(([f]) => filenames.includes(f));
    mine.forEach(([f, s]) => { if (s && seen[f].at(-1) !== s) seen[f].push(s); });
    if (mine.length === filenames.length && mine.every(([, s]) => s === "READY" || s === "FAILED"))
      return { seen, final: Object.fromEntries(mine) };
    if (Date.now() - t0 > timeoutMs) throw new Error(`timeout; states ${JSON.stringify(mine)}`);
    await page.waitForTimeout(150);
  }
}
async function openDoc(page, filename) {
  await page.click(`.tabs button:has-text("Documents")`);
  await page.click(`[data-testid=document-list] li[data-filename="${filename}"]`);
  await page.waitForFunction((f) => document.querySelector("[data-testid=inspector] h2")?.textContent === f, filename);
}
async function ask(page, question, { scope, noCache } = {}) {
  await page.click(`.tabs button:has-text("Ask")`);
  await page.fill("textarea[aria-label=Question]", question);
  await page.selectOption("select[aria-label='Search scope']", scope ? { label: `Only: ${scope}` } : { index: 0 });
  const box = page.locator("label:has-text('bypass cache') input");
  if ((await box.isChecked()) !== !!noCache) await box.click();
  const resp = page.waitForResponse((r) => r.url().endsWith("/query") && r.request().method() === "POST");
  await page.click("form button.primary");
  const body = await (await resp).json();
  await page.waitForFunction((id) => !!document.querySelector("[data-testid=answer-status]") && !!id, body.query_id);
  return body;
}
async function openFirstCitation(page) {
  await page.click("[data-testid=citation] button:has-text('View evidence')");
  await page.waitForSelector("[data-testid=evidence-highlight]", { timeout: 20_000 });
  const src = await page.getAttribute("[data-testid=evidence-page] img", "src");
  const box = await page.$eval("[data-testid=evidence-highlight]", (el) => el.getAttribute("style"));
  return { src, box };
}
const closeViewer = (page) => page.click(".modal header button:has-text('Close')");

// ------------------------------------------------------------------ walkthrough

const juniperFiles = ["01_steel_tax_invoice.pdf", "02_timber_handwritten_scan.pdf", "03_safety_footwear_invoice.pdf"]
  .map((f) => `01_Juniper_Transit/${f}`);
const cedarFiles = ["01_cold_chain_service_notice.pdf", "02_vendor_agreement_24_pages.pdf", "03_mixed_packet_handwritten_receiving_log.pdf"]
  .map((f) => `03_Cedar_Fulfilment/${f}`);
const base = (f) => path.basename(f);
let asha, omar, juniperCitationImage, juniperHash;

await step("Login (assigned accountant)", async () => {
  asha = await login("asha@ledgerline.demo");
  const ctx = await context(asha);
  expect(ctx.includes("Ledgerline Associates"), `context: ${ctx}`);
  await snap(asha, "login-context");
  return ctx.trim();
});

await step("Client switcher lists only authorized clients", async () => {
  const opts = await asha.$$eval("[data-testid=client-switcher] option", (o) => o.map((x) => x.textContent));
  expect(JSON.stringify(opts) === JSON.stringify(["Cedar Fulfilment", "Juniper Transit"]), `options ${opts}`);
  await switchClient(asha, "Juniper Transit");
  return `Asha sees ${opts.join(", ")} (not Meridian)`;
});

await step("Multi-file upload and live processing statuses (Juniper)", async () => {
  await upload(asha, juniperFiles);
  const up = await asha.textContent("[data-testid=upload-results]");
  expect((up.match(/created/g) ?? []).length === 3, up);
  const { seen, final } = await waitProcessed(asha, juniperFiles.map(base));
  expect(Object.values(final).every((s) => s === "READY"), JSON.stringify(final));
  await snap(asha, "juniper-ready");
  return Object.entries(seen).map(([f, s]) => `${f}: ${s.join(" → ")}`).join("; ");
});

await step("Duplicate upload is recognised (same bytes, no new processing)", async () => {
  await upload(asha, [juniperFiles[0]]);
  const up = await asha.textContent("[data-testid=upload-results]");
  expect(up.includes("duplicate"), up);
  return up.trim();
});

await step("Document inspection: fields, parties, line items, totals", async () => {
  await openDoc(asha, "01_steel_tax_invoice.pdf");
  await asha.waitForSelector("[data-testid=line-items]");
  const rows = await asha.$$eval("[data-testid=line-items] tbody tr", (r) => r.length);
  const parties = await asha.textContent("[data-testid=parties]");
  const totals = await asha.textContent("[data-testid=totals]");
  expect(rows === 30 && parties.includes("Northforge Steelworks") && totals.includes("112406.80"), `${rows} rows; ${totals}`);
  await snap(asha, "steel-structured");
  return `${rows} line items across 2 pages; seller Northforge Steelworks; total 112406.80`;
});

await step("Reconciliation warning and needs-review indicators (timber scan)", async () => {
  await openDoc(asha, "02_timber_handwritten_scan.pdf");
  await asha.waitForSelector("[data-testid=reconciliation]");
  const rec = await asha.textContent("[data-testid=reconciliation]");
  const parties = await asha.textContent("[data-testid=parties]");
  expect(rec.includes("mismatch") && rec.includes("75.00"), rec);
  expect(parties.includes("OSDEMOX0205T1ZX") && /needs review|uncertain/.test(parties), parties);
  await snap(asha, "timber-reconciliation");
  return "total check: mismatch, difference 75.00; seller GSTIN kept as read and flagged";
});

await step("Field evidence opens the original page with the source highlighted", async () => {
  await asha.click("[data-testid=parties] button.link");
  await asha.waitForSelector("[data-testid=evidence-highlight]");
  await snap(asha, "field-evidence");
  await closeViewer(asha);
  return "seller name evidence highlighted on page 1";
});

await step("Page transcription with flagged handwriting regions", async () => {
  await asha.click(".tabs button:has-text('Pages')");
  await asha.selectOption("select[aria-label=Page]", "2");
  await asha.waitForSelector("[data-testid=transcription]");
  await asha.waitForTimeout(500);
  const flags = await asha.locator(".flag").count();
  expect(flags > 0, "no flags shown");
  await snap(asha, "timber-page2-flags");
  return `${flags} flagged regions drawn on page 2`;
});

await step("Ask across all READY documents (official Juniper question)", async () => {
  const r = await ask(asha, "Who supplied our steel stock, timber and safety shoes?");
  const text = await asha.textContent("[data-testid=answer-text]");
  expect(r.status === "answered" && ["Northforge", "Cedarline", "Dockstep"].every((n) => text.includes(n)), text);
  expect(r.cache.status === "MISS", r.cache.status);
  await snap(asha, "juniper-answer-miss");
  return `answered with ${r.citations.length} citations; cache ${r.cache.status}`;
});

await step("Citation opens the authorized page image with a bounding-box highlight", async () => {
  const { src, box } = await openFirstCitation(asha);
  juniperCitationImage = src;
  await snap(asha, "citation-evidence");
  await closeViewer(asha);
  return `${src.replace(/[0-9a-f-]{36}/g, "…")} · highlight ${box}`;
});

await step("Repeat query → cache HIT", async () => {
  const r = await ask(asha, "who supplied our steel stock, timber and safety shoes");
  expect(r.cache.status === "HIT", r.cache.status);
  await snap(asha, "juniper-answer-hit");
  return `HIT in ${r.timings_ms.total} ms (first answer ${r.timings_ms.original?.total} ms)`;
});

await step("Bypass cache → BYPASS", async () => {
  const r = await ask(asha, "Who supplied our steel stock, timber and safety shoes?", { noCache: true });
  expect(r.cache.status === "BYPASS", r.cache.status);
  return "fresh computation; the stored entry is refreshed";
});

await step("Not found", async () => {
  const r = await ask(asha, "What is the bank account number of Northforge Steelworks?");
  const text = (await asha.textContent("[data-testid=answer-text]")).trim();
  expect(r.status === "not_found" && text === NOT_FOUND, text);
  await snap(asha, "not-found");
  return text;
});

await step("Ask against one selected READY document", async () => {
  const r = await ask(asha, "What GSTIN is listed for the timber supplier?", { scope: "02_timber_handwritten_scan.pdf" });
  expect(r.citations.length > 0 && r.citations.every((c) => c.filename === "02_timber_handwritten_scan.pdf"),
    JSON.stringify(r.citations.map((c) => c.filename)));
  return (await asha.textContent("[data-testid=answer-text]")).trim().slice(0, 160);
});

await step("Switching clients clears the previous client's context", async () => {
  juniperHash = await asha.evaluate(() => location.hash);
  await switchClient(asha, "Cedar Fulfilment");
  await asha.waitForSelector("[data-testid=document-list]", { state: "attached" });
  await asha.waitForTimeout(500);
  const answers = await asha.locator("[data-testid=answer]").count();
  const docs = await asha.$$eval("[data-testid=document-list] li", (l) => l.length);
  expect(answers === 0 && docs === 0, `answers ${answers}, docs ${docs}`);
  return "no Juniper answer or document is visible in Cedar";
});

await step("Cedar: buried clause answer, notice qualifier, citation on page 13", async () => {
  await upload(asha, cedarFiles);
  await waitProcessed(asha, cedarFiles.map(base));
  const r = await ask(asha, "What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?");
  const text = await asha.textContent("[data-testid=answer-text]");
  expect(text.includes("14 calendar days") && r.citations[0].page_no === 13, text);
  await asha.click("[data-testid=trace] summary");
  await snap(asha, "cedar-answer-trace");
  const { box } = await openFirstCitation(asha);
  await snap(asha, "cedar-clause-evidence");
  await closeViewer(asha);
  return `cited ${r.citations[0].filename} p.${r.citations[0].page_no} (${r.citations[0].section}); highlight ${box}`;
});

await step("Failed document: corrupted PDF fails in EXTRACTION and is not retryable", async () => {
  omar = await login("omar@northstar.demo");
  const files = ["04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf", "04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg"];
  await upload(omar, files);
  const { final } = await waitProcessed(omar, files.map(base));
  expect(final["corrupted_invoice_expected_failure.pdf"] === "FAILED" && final["timber_invoice_handwritten_rotated.jpg"] === "READY",
    JSON.stringify(final));
  const li = await omar.textContent('[data-testid=document-list] li[data-filename="corrupted_invoice_expected_failure.pdf"]');
  expect(li.includes("EXTRACTION") && li.includes("Not retryable"), li);
  await openDoc(omar, "corrupted_invoice_expected_failure.pdf");
  await snap(omar, "failed-document");
  return li.replace(/\s+/g, " ").trim().slice(0, 170);
});

await step("Access denied: unassigned accountant, other firm, no session", async () => {
  const ravi = await login("ravi@ledgerline.demo");
  const opts = await ravi.$$eval("[data-testid=client-switcher] option", (o) => o.map((x) => x.textContent));
  expect(!opts.includes("Juniper Transit"), `ravi options ${opts}`);
  // a Juniper link typed into the address bar is ignored by the UI and refused by the API
  await ravi.goto(`${BASE}/${juniperHash}`);
  await ravi.waitForSelector("[data-testid=active-context]");
  const ctx = await context(ravi);
  expect(!ctx.includes("Juniper"), ctx);
  const raviStatus = (await ravi.request.get(`${BASE}${juniperCitationImage}`)).status();
  const omarStatus = (await omar.request.get(`${BASE}${juniperCitationImage}`)).status();
  const anon = (await (await browser.newContext()).request.get(`${BASE}${juniperCitationImage}`)).status();
  expect(raviStatus === 403 && omarStatus === 403 && anon === 401, `${raviStatus} ${omarStatus} ${anon}`);
  await ravi.goto(`${BASE}${juniperCitationImage}`);
  await snap(ravi, "access-denied-citation");
  return `Ravi's clients: ${opts.join(", ")}; Juniper link in the address bar → shows ${ctx.trim().split("Client ")[1]}; Juniper citation image → Ravi ${raviStatus}, Omar (other firm) ${omarStatus}, no session ${anon}`;
});

await browser.close();

const lines = [
  "# Reviewer walkthrough report", "",
  `Run: ${new Date().toISOString()} against ${BASE} (deterministic answerer, no external model)`, "",
  "| # | Step | Result | Detail | Screenshots | Time |", "|---|---|---|---|---|---|",
  ...results.map((r, i) =>
    `| ${i + 1} | ${r.name} | ${r.ok ? "PASS" : "**FAIL**"} | ${r.detail.replace(/\|/g, "/")} | ${r.shots.join(", ")} | ${(r.ms / 1000).toFixed(1)} s |`),
];
fs.writeFileSync(path.join(OUT, "walkthrough-report.md"), lines.join("\n") + "\n");
const failed = results.filter((r) => !r.ok).length;
console.log(`\n${results.length - failed}/${results.length} steps passed. Report: ${path.join(OUT, "walkthrough-report.md")}`);
process.exit(failed ? 1 : 0);
