/**
 * Walks through the dashboard in headless Chrome against a running stack, and fails on any
 * console error. Needs Node 22 or later and Chrome, nothing else.
 *
 *     CHROME=/path/to/chrome node scripts/check_dashboard.mjs [screenshot directory]
 */
import { spawn } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const WEB = process.env.WEB_URL ?? "http://127.0.0.1:3000";
const PORT = 9333;
const shots = process.argv[2];
let failures = 0;
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

const chrome = spawn(
  process.env.CHROME ?? "google-chrome",
  [
    "--headless=new",
    "--no-sandbox",
    "--no-first-run",
    "--window-size=1440,900",
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${mkdtempSync(join(tmpdir(), "tomato-chrome-"))}`,
    "about:blank",
  ],
  { stdio: "ignore" },
);
process.on("exit", () => chrome.kill());

async function openPage(name) {
  const target = await (
    await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: "PUT" })
  ).json();
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((done) => (socket.onopen = done));
  const waiting = new Map();
  const problems = [];
  let id = 0;
  socket.onmessage = ({ data }) => {
    const { id: reply, method, params, result } = JSON.parse(data);
    if (reply) waiting.get(reply)?.(result);
    if (method === "Runtime.exceptionThrown")
      problems.push(params.exceptionDetails.exception?.description ?? params.exceptionDetails.text);
    if (method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(params.type))
      problems.push(params.args.map((a) => a.value ?? a.description).join(" "));
    if (method === "Log.entryAdded" && ["error", "warning"].includes(params.entry.level))
      problems.push(`${params.entry.text} ${params.entry.url ?? ""}`);
  };
  const send = (method, params = {}) =>
    new Promise((done) => {
      waiting.set(++id, done);
      socket.send(JSON.stringify({ id, method, params }));
    });
  for (const domain of ["Runtime", "Log", "Page", "Network"]) await send(`${domain}.enable`);

  const js = async (expression) =>
    (await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })).result
      ?.value;
  const page = {
    problems,
    send,
    js,
    check(what, ok) {
      if (!ok) failures++;
      console.log(`${ok ? "PASS" : "FAIL"}  ${name}: ${what}`);
    },
    /** Wait until `selector` has an element whose text matches. */
    async sees(pattern, seconds = 15, selector = "body") {
      const end = Date.now() + seconds * 1000;
      while (Date.now() < end) {
        const texts = await js(
          `[...document.querySelectorAll(${JSON.stringify(selector)})].map((e) => e.innerText)`,
        );
        if (texts?.some((text) => pattern.test(text))) return true;
        await sleep(250);
      }
      return false;
    },
    click: (pattern) =>
      js(`(() => {
        const button = [...document.querySelectorAll("button")].find(
          (b) => !b.disabled && ${pattern}.test(b.innerText + " " + (b.ariaLabel ?? "")));
        button?.click();
        return Boolean(button);
      })()`),
    async open(view) {
      await send("Page.navigate", { url: `${WEB}/#${view}` });
      await sleep(1000);
    },
    async shot(file) {
      if (!shots) return;
      const { data } = await send("Page.captureScreenshot");
      writeFileSync(join(shots, `${file}.png`), Buffer.from(data, "base64"));
    },
  };
  return page;
}

async function customer() {
  const page = await openPage("customer");
  await page.open("order");
  page.check("restaurants are listed", await page.sees(/Tomato Test Kitchen/, 30));
  await page.click(/Tomato Test Kitchen/);
  await page.sees(/Margherita/);
  await page.shot("menu");
  await page.click(/Add Margherita/);
  await page.sees(/Delivery address/);
  await page.js(`(() => {
    const input = document.querySelector("input[autocomplete=street-address]");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, "Dashboard check");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
  await sleep(300);
  page.check("an order can be placed", await page.click(/Place order/));
  page.check("tracking is live", await page.sees(/LIVE SSE/));
  await page.click(/Copy order ID/);
  const copied = await page.js(
    `Boolean(document.querySelector("[aria-label='Order ID copied'], code.select-all"))`,
  );
  page.check("the order ID can be copied", copied);
  await page.click(/Why is it late/);
  page.check("support answers", await page.sees(/Verified tool calls/));
  page.check("an arrival time appears", await page.sees(/ARRIVING IN\s+\d+:\d\d/, 60));
  await page.shot("track");
  page.check("the order is delivered", await page.sees(/^Delivered/, 90, "h2[aria-live]"));

  page.check("nothing in the console", page.problems.length === 0);
  await page.send("Network.emulateNetworkConditions", {
    offline: true,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: -1,
  });
  await page.click(/Refresh/);
  page.check("a lost connection is explained", await page.sees(/Cannot reach the server/, 10));
  await page.shot("offline");
  return page.problems.filter((p) => !/ERR_INTERNET_DISCONNECTED/.test(p));
}

async function operations() {
  const page = await openPage("operations");
  await page.open("tower");
  page.check("the control tower loads", await page.sees(/ONLINE RIDERS/, 30));
  await page.shot("tower");
  await page.open("lab");
  await page.click(/Fire 20-rider race/);
  page.check("the race has one winner", await page.sees(/1\s+winner[\s\S]*19\s+blocked/, 30));
  await page.click(/Bring .* online/);
  await sleep(3000);
  await page.click(/Create a test order/);
  page.check("riders get an offer", await page.sees(/Accept offer/, 45));
  await sleep(1200);
  // Switch rider first: the button must not pair the new rider with the old one's offer.
  const other = "[aria-label='Riders asked this round'] button[aria-pressed=false]";
  await page.js(`(async () => {
    document.querySelector(${JSON.stringify(other)})?.click();
    await new Promise((done) => setTimeout(done));
  })()`);
  await page.click(/Simulate late accept/);
  page.check("a late accept is refused", await page.sees(/OFFER_EXPIRED/));
  await page.shot("lab");
  await page.click(/Cancel order/);
  await page.open("health");
  page.check("health shows its checks", await page.sees(/Postgres\s+OK[\s\S]*Redis\s+OK/));
  await page.shot("health");
  await page.open("kitchen");
  page.check("the kitchen loads", await page.sees(/New orders[\s\S]*Waiting for pickup/));
  await page.shot("kitchen");
  await page.open("rider");
  page.check("the rider page loads", await page.sees(/You are offline/));
  await page.shot("rider");
  for (const view of ["order", "track", "kitchen", "rider", "tower", "lab", "health"]) {
    await page.open(view);
    const found = await page.js(`Boolean(document.querySelector("[aria-label=Refresh]"))`);
    if (!found) page.check(`${view} has a refresh button`, false);
  }
  // Chrome logs every 409; the refused late accept is one on purpose. HTTP/2 has no reason phrase.
  return page.problems.filter((p) => !/409 \((Conflict)?\).*\/accept/.test(p));
}

for (let i = 0; i < 100; i++) {
  if (await fetch(`http://127.0.0.1:${PORT}/json/version`).catch(() => null)) break;
  await sleep(200);
}
const problems = (await Promise.all([customer(), operations()])).flat();
for (const problem of new Set(problems)) console.log(`FAIL  console: ${problem}`);
failures += problems.length;
console.log(failures ? `${failures} FAILED` : "PASS");
process.exit(failures ? 1 : 0);
