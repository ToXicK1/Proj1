import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";

// Phase 3e: the whole defect loop in the browser, on the managed stack after accounts.spec.ts and ide.spec.ts (one
// worker, alphabetical order), in their "Clinic booking" project with its repository. QA finds a bug in a manual run
// and raises it; QA triages and assigns it; the developer starts, fixes it in a change set and sends it to retest once
// another developer approved and merged it; QA retests on the merged build, closes the defect with that passing
// result and signs off the commit. Each person's own steps happen in their own screens; setting up the people, the
// test case and the fix's commit uses the same API the screens use. Nothing is simulated: the real stack decides.
const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL ?? "";
const ADMIN_OWN = "my-own-password-2026";  // the throwaway admin's password, set by accounts.spec.ts on the test stack
const OWN = "qa-loop-password-2026";       // test-only passwords for the people this spec adds

test.skip(!process.env.E2E_ADMIN_TEMP, "run on a managed stack prepared by the script (after accounts.spec.ts)");

type Api = { request: APIRequestContext; csrf: string };

async function apiSignIn(browser: Browser, email: string, password: string): Promise<Api> {
  const context = await browser.newContext();
  const r = await context.request.post("/api/v1/auth/login", { data: { email, password } });
  expect(r.ok(), await r.text()).toBeTruthy();
  const csrf = (await r.json()).csrf_token as string;
  return { request: context.request, csrf };
}

async function call(api: Api, method: "get" | "post" | "put", path: string, data?: unknown) {
  const r = await api.request[method](path, { headers: { "X-CSRF-Token": api.csrf }, ...(data === undefined ? {} : { data }) });
  expect(r.ok(), `${method} ${path}: ${r.status()} ${await r.text()}`).toBeTruthy();
  return r.json();
}

async function uiSignIn(browser: Browser, email: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(OWN);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /Good (morning|afternoon|evening)/ })).toBeVisible({ timeout: 60_000 });
  return page;
}

test("a defect goes to the developer and back: fix, review, retest, close and sign-off", async ({ browser }) => {
  test.setTimeout(600_000);
  const admin = await apiSignIn(browser, ADMIN_EMAIL, ADMIN_OWN);
  const org = (await call(admin, "get", "/api/v1/orgs")).items[0].id as string;
  const projects = (await call(admin, "get", "/api/v1/projects")).items as { id: string; name: string }[];
  const project = projects.find((p) => p.name === "Clinic booking")!.id;
  const base = `/api/v1/projects/${project}`;

  // Three people: QA, the developer who fixes, and a second developer who reviews the fix.
  const tag = Date.now().toString(36);
  const people: Record<string, { email: string; api: Api }> = {};
  for (const [name, profile] of [["quinn", "qa_security"], ["dana", "software_developer"], ["ravi", "software_developer"]]) {
    const email = `${name}-${tag}@example.com`;
    const made = await call(admin, "post", `/api/v1/orgs/${org}/people`, {
      email, display_name: name[0].toUpperCase() + name.slice(1), role: "member", profiles: [profile] });
    const api = await apiSignIn(browser, email, made.temporary_password);
    await call(api, "post", "/api/v1/auth/password", { current_password: made.temporary_password, new_password: OWN });
    people[name] = { email, api };
  }
  const qaApi = people.quinn.api;
  const caseItem = await call(qaApi, "post", `${base}/work/qa_security/items`, { kind: "test_case", title: "Opening hours are shown",
    body: { objective: "The clinic's opening hours are shown", test_type: "functional",
      steps: [{ action: "Open the home page", expected: "Opening hours 08:00-18:00 are shown" }] } });

  // 1. QA runs the case by hand, it fails, and QA raises the defect from the failed result.
  const qa = await uiSignIn(browser, people.quinn.email);
  const wb = `/projects/${project}/qa-workbench`;
  await qa.goto(`${wb}?tab=runs`);
  await qa.getByRole("button", { name: "New manual run" }).click();
  const start = qa.getByRole("form", { name: "Start a test run" });
  await start.getByLabel("Run title").fill("Opening hours check");
  await start.getByRole("checkbox", { name: new RegExp(caseItem.key) }).check();
  await start.getByRole("button", { name: "Start the run" }).click();
  const result = qa.getByRole("region", { name: `Result ${caseItem.key}` });
  await result.getByLabel("Step 1 actual result").fill("No opening hours anywhere on the page");
  await result.getByLabel("Step 1 result").selectOption("failed");
  await result.getByLabel(`Result of ${caseItem.key}`).selectOption("failed");
  await result.getByRole("button", { name: "Record result" }).click();
  await result.getByRole("button", { name: "Raise a defect" }).click({ timeout: 30_000 });
  await expect(result).toContainText(/DEF-\d+/, { timeout: 30_000 });
  await qa.getByRole("button", { name: "Complete the run" }).click();

  // 2. QA triages it and assigns it to Dana.
  await qa.goto(`${wb}?tab=defects`);
  const board = qa.getByRole("list", { name: "Defect board" });
  await board.getByRole("button", { name: /Opening hours are shown/ }).first().click();
  const detail = qa.getByRole("region", { name: /^Defect DEF-/ });
  await detail.getByRole("button", { name: "Triage" }).click();
  await detail.getByLabel("Assign to").selectOption({ label: "Dana" });
  await detail.getByRole("button", { name: "Assign" }).click();
  await expect(detail).toContainText("Assigned", { timeout: 30_000 });
  const defectKey = ((await detail.getByRole("heading").textContent()) ?? "").split(" ·")[0];

  // 3. Dana starts work in her workspace, commits the fix on a branch and opens a change set, and marks it fixed.
  const dana = await uiSignIn(browser, people.dana.email);
  await dana.goto(`/projects/${project}/work/dev?m=defects`);
  await dana.getByRole("list", { name: "Defect board" }).getByRole("button", { name: new RegExp(defectKey) }).click();
  const mine = dana.getByRole("region", { name: `Defect ${defectKey}` });
  await mine.getByRole("button", { name: "Start work" }).click();
  await expect(mine).toContainText("In progress", { timeout: 30_000 });
  await call(people.dana.api, "post", `${base}/repository/commits`, { branch: `fix/${tag}`, message: `Show opening hours (${defectKey})`,
    files: [{ path: "hours.txt", content: "Opening hours 08:00-18:00\n" }] });
  const cs = await call(people.dana.api, "post", `${base}/repository/change-sets`, { branch: `fix/${tag}`, title: `Fix ${defectKey}` });
  await dana.reload();
  await dana.getByRole("list", { name: "Defect board" }).getByRole("button", { name: new RegExp(defectKey) }).click();
  const fix = mine.getByLabel("Change set with the fix");
  const option = fix.locator("option", { hasText: `#${cs.number} ` });
  await expect(option).toHaveCount(1, { timeout: 30_000 });
  await fix.selectOption({ label: ((await option.textContent()) ?? "").trim() });
  await mine.getByRole("button", { name: "Mark fixed" }).click();
  await expect(mine).toContainText("Fixed", { timeout: 30_000 });

  // Sending it to retest before review is refused by the server.
  await mine.getByRole("button", { name: "Send to retest" }).click();
  await expect(mine.getByRole("alert")).toContainText("must be approved in code review", { timeout: 30_000 });

  // 4. Ravi reviews, approves and merges the fix; then Dana sends it to retest.
  await call(people.ravi.api, "post", `${base}/repository/change-sets/${cs.id}/decision`, { decision: "approve", reviewed_sha: cs.head_sha });
  await call(people.ravi.api, "post", `${base}/repository/change-sets/${cs.id}/merge`);
  await dana.reload();
  await dana.getByRole("list", { name: "Defect board" }).getByRole("button", { name: new RegExp(defectKey) }).click();
  await mine.getByRole("button", { name: "Send to retest" }).click();
  await expect(mine).toContainText("Ready for retest", { timeout: 30_000 });

  // 5. QA starts the retest, runs the case again on the merged build, and it passes.
  await qa.goto(`${wb}?tab=defects`);
  await board.getByRole("button", { name: new RegExp(defectKey) }).click();
  await detail.getByRole("button", { name: "Start retest" }).click();
  await expect(detail).toContainText("Retesting", { timeout: 30_000 });
  await qa.goto(`${wb}?tab=runs`);
  await qa.getByRole("button", { name: "New manual run" }).click();
  await start.getByLabel("Run title").fill(`Retest ${defectKey}`);
  await start.getByRole("checkbox", { name: new RegExp(caseItem.key) }).check();
  await start.getByRole("button", { name: "Start the run" }).click();
  await result.getByLabel("Step 1 actual result").fill("Opening hours 08:00-18:00 are shown");
  await result.getByLabel("Step 1 result").selectOption("passed");
  await result.getByLabel(`Result of ${caseItem.key}`).selectOption("passed");
  await result.getByRole("button", { name: "Record result" }).click();
  await expect(result).toContainText("Passed", { timeout: 30_000 });
  await qa.getByRole("button", { name: "Complete the run" }).click();

  // 6. QA closes the defect with that passing result.
  await qa.goto(`${wb}?tab=defects`);
  await board.getByRole("button", { name: new RegExp(defectKey) }).click();
  await detail.getByLabel("Passing retest result").selectOption({ index: 1 });
  await detail.getByRole("button", { name: "Close: retest passed" }).click();
  await expect(detail).toContainText("Closed", { timeout: 30_000 });
  await expect(detail).toContainText("passed in run");

  // 7. QA prepares the sign-off of the merged commit and signs it off.
  await qa.goto(`${wb}?tab=signoff`);
  const gates = qa.getByRole("list", { name: "Sign-off gates" }).first();
  await expect(gates).toBeVisible({ timeout: 60_000 });
  await expect(gates).not.toContainText("Blocks sign-off");
  await qa.getByRole("button", { name: "Prepare a sign-off" }).click();
  const signoff = qa.getByRole("listitem", { name: /^Sign-off \d+$/ }).first();
  await expect(signoff).toContainText("Waiting for QA's decision", { timeout: 120_000 });
  await signoff.getByRole("button", { name: "Sign off the commit" }).click();
  await expect(signoff).toContainText("Signed off", { timeout: 30_000 });
  await expect(signoff).toContainText(`Signed off by Quinn`);
});
