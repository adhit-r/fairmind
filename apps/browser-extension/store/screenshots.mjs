// Checks that the packed zip loads in Edge, then makes the store screenshots (1280x800) and the Edge logo.
// Run with `npm run store` (packs first). Needs Microsoft Edge installed; Playwright loads unpacked extensions there.
//
// Every AI site is a stand-in page routed by Playwright: no real site, account or person is used. The screenshot copy
// of the extension gets stand-in managed settings for "Acme" through a shim, because managed settings only come from
// device management; the zip itself is checked unchanged.
import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright";

const here = new URL(".", import.meta.url).pathname;
const zip = join(here, "../dist/fairmind-browser-extension.zip");
const tmp = mkdtempSync(join(tmpdir(), "fairmind-ext-"));
const shipped = join(tmp, "shipped");
execFileSync("unzip", ["-q", zip, "-d", shipped]);

// FairMind's browser-report address, stood in by a local server that keeps what it receives.
const received = [];
const server = createServer((req, res) => {
  let body = "";
  req.on("data", (c) => (body += c));
  req.on("end", () => (received.push(JSON.parse(body)), res.end("{}")));
}).listen(0, "127.0.0.1");
await new Promise((r) => server.once("listening", r));

const SETTINGS = {
  url: `http://127.0.0.1:${server.address().port}/api/v1/public/browser-report`,
  token: "fmbx_stand_in_token_for_screenshots_only",
  organisation: "Acme",
  domains: ["acme.example"],
  workspaces: {},
  banner: true,
  person: "sam@acme.example",
};

// A plain chat page with no site's branding; each stand-in shows its account the way sites.js reads it.
const page = (extra = "") => `<!doctype html><html><head><meta charset="utf-8"><title>AI assistant</title><style>
body{margin:0;height:100vh;display:flex;font:15px/1.5 system-ui,sans-serif;color:#1f2328;background:#fafaf8}
nav{width:240px;background:#f0f0ec;padding:20px;display:flex;flex-direction:column;gap:10px}
nav b{font-size:14px} nav span{height:12px;border-radius:6px;background:#e0e0da}
main{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:22px}
h1{margin:0;font-size:28px;font-weight:500}
.box{width:620px;height:110px;border:1px solid #dcdcd6;border-radius:18px;background:#fff;padding:16px;color:#8a8f98;box-sizing:border-box}
</style></head><body><nav><b>Chats</b><span></span><span style="width:70%"></span><span style="width:85%"></span></nav>
<main><h1>What can I help with?</h1><div class="box">Ask anything</div></main>${extra}</body></html>`;

const STAND_INS = {
  "https://claude.ai/": page(),
  "https://claude.ai/api/account": JSON.stringify({ email_address: "sam.personal@example.org", memberships: [] }),
  "https://chatgpt.com/": page(
    `<script id="client-bootstrap" type="application/json">{"authStatus":"logged_in","auth":{"reauthenticationParams":{"login_hint":"sam@acme.example"}}}</script>`,
  ),
  "https://gemini.google.com/": page(`<a href="https://accounts.google.com/SignOutOptions" aria-label="Google Account: Sam (sam@acme.example)"></a>`),
  "https://www.perplexity.ai/": page(),
  "https://www.perplexity.ai/api/auth/session": "{}",
  // Edge does not run extensions on copilot.microsoft.com (seen 2026-12-13); copilot.com, also in the manifest, works.
  "https://copilot.com/": page(),
};

async function launch(dir) {
  const ctx = await chromium.launchPersistentContext(mkdtempSync(join(tmp, "profile-")), {
    channel: "msedge",
    headless: true,
    viewport: { width: 1280, height: 800 },
    args: [`--disable-extensions-except=${dir}`, `--load-extension=${dir}`],
  });
  await ctx.route(/^https:\/\//, (route) => {
    const body = STAND_INS[route.request().url()];
    if (body === undefined) return route.abort();
    return route.fulfill({ body, contentType: body.startsWith("<") ? "text/html" : "application/json" });
  });
  const worker = ctx.serviceWorkers()[0] || (await ctx.waitForEvent("serviceworker"));
  return { ctx, worker, id: new URL(worker.url()).host };
}

const results = (worker) => worker.evaluate(() => chrome.storage.local.get("results").then((r) => r.results || {}));
const assert = (ok, what) => {
  if (!ok) throw new Error(`Check failed: ${what}`);
  console.log(`ok - ${what}`);
};

// 1. The zip as shipped: it loads, and with no managed settings it does nothing.
{
  const { ctx, worker, id } = await launch(shipped);
  assert(/^[a-p]{32}$/.test(id), "the packed zip loads and its service worker starts");
  const popup = await ctx.newPage();
  await popup.goto(`chrome-extension://${id}/popup.html`);
  assert((await popup.textContent("#intro")).startsWith("Not set up"), "the popup says it is not set up without managed settings");
  const site = await ctx.newPage();
  await site.goto("https://claude.ai/");
  await site.waitForTimeout(3000);
  assert(Object.keys(await results(worker)).length === 0 && received.length === 0, "without settings it records and sends nothing");
  await ctx.close();
}

// 2. A copy with Acme's stand-in settings, for the screenshots.
const shoot = join(tmp, "shoot");
cpSync(shipped, shoot, { recursive: true });
const shim = `chrome.storage.managed.get = () => Promise.resolve(${JSON.stringify(SETTINGS)}); // screenshots only\n`;
for (const f of ["background.js", "popup.js"]) writeFileSync(join(shoot, f), shim + readFileSync(join(shoot, f), "utf8"));
{
  const { ctx, worker, id } = await launch(shoot);
  const sites = ["https://chatgpt.com/", "https://gemini.google.com/", "https://www.perplexity.ai/", "https://copilot.com/", "https://claude.ai/"];
  let tab;
  for (const url of sites) {
    tab = await ctx.newPage();
    await tab.goto(url);
    const key = { "chatgpt.com": "chatgpt", "gemini.google.com": "gemini", "www.perplexity.ai": "perplexity", "copilot.com": "copilot", "claude.ai": "claude" }[new URL(url).host];
    for (let i = 0; i < 40 && !(await results(worker))[key]; i++) await tab.waitForTimeout(250);
  }
  const r = await results(worker);
  assert(r.chatgpt?.class === "work" && r.gemini?.class === "work", "company accounts are recognised (ChatGPT, Gemini)");
  assert(r.claude?.class === "personal", "another account is recognised (Claude)");
  assert(r.perplexity?.reason === "not_signed_in" && r.copilot?.reason === "visit", "signed out and visit-only sites are recognised");
  const sent = received.flatMap((b) => b.sites.map((s) => s.class));
  assert(received.length === 5 && received.every((b) => b.person === SETTINGS.person && !JSON.stringify(b).includes("sam.personal")), "only the answer and the person named by settings are sent");
  assert(sent.includes("personal"), "the personal answer reached FairMind");

  // The banner on the stand-in page, as people see it.
  await tab.waitForFunction(() => getComputedStyle(document.documentElement.lastElementChild).position === "fixed");
  await tab.bringToFront();
  await tab.screenshot({ path: join(here, "screenshot-banner.png") });
  const background = (await tab.screenshot()).toString("base64");

  // The popup, laid over the same page where the toolbar button opens it.
  const popup = await ctx.newPage();
  await popup.setViewportSize({ width: 380, height: 800 });
  await popup.goto(`chrome-extension://${id}/popup.html`);
  await popup.waitForSelector("#today .row");
  const card = (await popup.locator("main").screenshot()).toString("base64");
  const frame = await ctx.newPage();
  await frame.setContent(`<body style="margin:0;width:1280px;height:800px;position:relative;overflow:hidden">
    <img src="data:image/png;base64,${background}" style="position:absolute;inset:0;filter:brightness(.92)">
    <img src="data:image/png;base64,${card}" style="position:absolute;top:12px;right:16px;border-radius:12px;box-shadow:0 12px 40px rgba(21,23,26,.22),0 0 0 1px rgba(21,23,26,.08)">
  </body>`);
  await frame.screenshot({ path: join(here, "screenshot-popup.png") });

  // Edge asks for a square store logo, 300x300 recommended: the toolbar icon, drawn larger.
  await frame.setViewportSize({ width: 300, height: 300 });
  await frame.setContent(`<body style="margin:0"><div style="width:300px;height:300px;border-radius:56px;background:#ff6b35"></div></body>`);
  await frame.screenshot({ path: join(here, "logo-300.png"), omitBackground: true });
  await ctx.close();
}
server.close();
console.log(`Wrote screenshot-banner.png, screenshot-popup.png and logo-300.png in ${here}`);
