import { readFile } from "node:fs/promises";
import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";
import { Client } from "pg";

// Phase 4a: a C4 diagram in the Architecture Studio, on the managed stack after accounts.spec.ts, in its "Clinic
// booking" project. The architect draws it, links a shape to a component record, saves versions, reloads, compares them,
// sees it drawn by Mermaid in the browser, and submits it; a second architect approves it; a developer then reads it.
// Phase 4b: the data model is drawn in the database designer, and PostgreSQL itself runs the SQL it exports.
const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL ?? "";
const ADMIN_OWN = "my-own-password-2026";  // the throwaway admin's password, set by accounts.spec.ts on the test stack
const OWN = "studio-password-2026";        // test-only password for the people this spec adds

test.skip(!process.env.E2E_ADMIN_TEMP, "run on a managed stack prepared by the script (after accounts.spec.ts)");

type Api = { request: APIRequestContext; csrf: string };

async function apiSignIn(browser: Browser, email: string, password: string): Promise<Api> {
  const context = await browser.newContext();
  const r = await context.request.post("/api/v1/auth/login", { data: { email, password } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return { request: context.request, csrf: (await r.json()).csrf_token as string };
}

async function call(api: Api, method: "get" | "post", path: string, data?: unknown) {
  const r = await api.request[method](path, { headers: { "X-CSRF-Token": api.csrf }, ...(data === undefined ? {} : { data }) });
  expect(r.ok(), `${method} ${path}: ${r.status()} ${await r.text()}`).toBeTruthy();
  return r.json();
}

async function uiSignIn(browser: Browser, email: string): Promise<Page> {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(OWN);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /Good (morning|afternoon|evening)/ })).toBeVisible({ timeout: 60_000 });
  return page;
}

/** Two architects and a developer, new for each test, in the project that accounts.spec.ts made. */
async function team(browser: Browser) {
  const admin = await apiSignIn(browser, ADMIN_EMAIL, ADMIN_OWN);
  const org = (await call(admin, "get", "/api/v1/orgs")).items[0].id as string;
  const projects = (await call(admin, "get", "/api/v1/projects")).items as { id: string; name: string }[];
  const project = projects.find((p) => p.name === "Clinic booking")!.id;
  const tag = Date.now().toString(36);
  const people: Record<string, { email: string; api: Api }> = {};
  for (const [name, profile] of [["asha", "solution_architect"], ["bo", "solution_architect"], ["dev", "software_developer"]]) {
    const email = `${name}-${tag}@example.com`;
    const made = await call(admin, "post", `/api/v1/orgs/${org}/people`, {
      email, display_name: name[0].toUpperCase() + name.slice(1), role: "member", profiles: [profile] });
    const api = await apiSignIn(browser, email, made.temporary_password);
    await call(api, "post", "/api/v1/auth/password", { current_password: made.temporary_password, new_password: OWN });
    people[name] = { email, api };
  }
  return { project, tag, people };
}

test("an architect draws, versions and gets a C4 diagram approved", async ({ browser }, info) => {
  test.setTimeout(300_000);
  const { project, tag, people } = await team(browser);
  const component = await call(people.asha.api, "post", `/api/v1/projects/${project}/work/solution_architect/items`, {
    kind: "component", title: "Booking API", body: { responsibility: "Takes bookings", type: "service" } });

  // 1. Draw a container diagram.
  const page = await uiSignIn(browser, people.asha.email);
  const errors: string[] = [];
  const outside: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (r) => { if (!/^(blob|data):/.test(r.url()) && new URL(r.url()).host !== new URL(page.url()).host) outside.push(r.url()); });
  const studio = `/projects/${project}/architecture-studio`;
  await page.goto(studio);
  await page.getByRole("button", { name: "New diagram" }).click({ timeout: 60_000 });
  const fresh = page.getByRole("region", { name: "New diagram" });
  await fresh.getByLabel("Title").fill(`Booking containers ${tag}`);
  await fresh.getByLabel("Level").selectOption("container");
  const tools = page.getByRole("group", { name: "Diagram tools" });
  const panel = page.getByRole("complementary", { name: "Selected shape or arrow" });
  const add = async (shape: string, name: string) => {
    await tools.getByLabel("Shape").selectOption({ label: shape });
    await tools.getByLabel("Name").fill(name);
    await tools.getByRole("button", { name: /^Add / }).click();
    await expect(panel.getByRole("heading", { name: shape })).toBeVisible();
  };
  await add("Trust boundary", "Clinic network");
  await add("Container", "Booking API");
  await panel.getByLabel("Inside boundary").selectOption({ label: "Clinic network" });
  await panel.getByLabel("Technology").fill("FastAPI");
  await add("Person", '1. Patient & "carer" <b>');
  await panel.getByLabel("Draw an arrow to").selectOption({ label: "Booking API" });
  await panel.getByLabel("What it does").fill("books appointments");
  await fresh.getByRole("button", { name: "Create the diagram" }).click();
  const diagram = page.getByRole("region", { name: /^Diagram AR-/ });
  await expect(diagram).toContainText("version 1", { timeout: 30_000 });

  // 2. Link the shape to its component record, add a database, arrange, and save version 2.
  await diagram.locator(".react-flow__node", { hasText: "Booking API" }).click();
  await panel.getByLabel("Component record").selectOption({ label: `${component.key} Booking API` });
  await add("Database", "Bookings");
  await panel.getByLabel("Inside boundary").selectOption({ label: "Clinic network" });
  await tools.getByRole("button", { name: "Arrange" }).click();
  await diagram.locator(".react-flow__node", { hasText: "Booking API" }).click();
  await panel.getByLabel("Draw an arrow to").selectOption({ label: "Bookings" });
  await diagram.getByLabel("What changed").fill("Added the database");
  await page.locator(".react-flow__controls-fitview").click();
  await page.screenshot({ path: info.outputPath("studio.png"), fullPage: true });
  await diagram.getByRole("button", { name: "Save as version 2" }).click();
  await expect(diagram.getByRole("status")).toContainText("Saved as version 2", { timeout: 30_000 });

  // 3. Drag a shape with the mouse: that alone is a change, saved as version 3.
  const patient = diagram.locator(".react-flow__node", { hasText: "Patient" });
  const box = (await patient.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 80, box.y + box.height / 2 + 10, { steps: 6 });
  await page.mouse.up();
  await diagram.getByRole("button", { name: "Save as version 3" }).click();
  await expect(diagram.getByRole("status")).toContainText("Saved as version 3", { timeout: 30_000 });

  // 4. Reload: everything is still there, and the versions say what changed.
  await page.reload();
  await expect(diagram).toContainText("version 3", { timeout: 60_000 });
  await expect(diagram.locator(".react-flow__node")).toHaveCount(4);
  await expect(diagram.locator(".react-flow__edge")).toHaveCount(2);
  await diagram.getByRole("button", { name: "Versions" }).click();
  const changes = diagram.getByRole("list", { name: "Changes between the versions" });
  await expect(changes).toContainText('moved Person "1. Patient');
  await diagram.getByRole("combobox", { name: "From" }).selectOption("1");
  await expect(changes).toContainText('Database "Bookings"');
  await expect(changes).toContainText(`component record: none → ${component.key}`);
  await page.screenshot({ path: info.outputPath("versions.png"), fullPage: true });

  // 5. Mermaid draws it in the browser; drawing fetches nothing from anywhere else (the app's own font came earlier).
  outside.length = 0;
  await diagram.getByRole("button", { name: "Mermaid", exact: true }).click();
  const drawn = diagram.getByRole("img", { name: /drawn by Mermaid/ });
  await expect(drawn).toBeVisible({ timeout: 60_000 });
  expect(await drawn.evaluate((i: HTMLImageElement) => i.decode().then(() => i.naturalWidth))).toBeGreaterThan(100);
  const words = await drawn.evaluate(async (i: HTMLImageElement) => new DOMParser()
    .parseFromString(await (await fetch(i.src)).text(), "image/svg+xml").documentElement.textContent!.replace(/\s+/g, ""));
  expect(words).toContain('1.Patient&"carer"<b>[Person]');  // shown as typed: not markup, not escape codes
  expect(outside).toEqual([]);
  await page.screenshot({ path: info.outputPath("mermaid.png"), fullPage: true });
  const file = page.waitForEvent("download");
  await diagram.getByRole("button", { name: "Download JSON" }).click();
  expect((await file).suggestedFilename()).toMatch(/^AR-\d+-v3\.json$/);

  // 6. Submitted for review; the one who drew it cannot approve it, a second architect can.
  await diagram.getByRole("button", { name: "Submit for review" }).click();
  await expect(diagram.getByRole("status")).toContainText("submitted with version 3", { timeout: 30_000 });
  await page.getByRole("button", { name: "Reviews" }).click();
  await page.getByRole("button", { name: "Approve" }).first().click();
  await expect(page.getByRole("alert")).toBeVisible({ timeout: 30_000 });
  const second = await uiSignIn(browser, people.bo.email);
  await second.goto(`${studio}?tab=reviews`);
  const review = second.getByRole("region", { name: /^Package \d+$/ }).filter({ hasText: `Booking containers ${tag}` });
  await review.getByRole("button", { name: "Approve" }).click({ timeout: 60_000 });
  await expect(review).toContainText("Approved", { timeout: 30_000 });

  // 7. A developer reads the approved diagram and cannot change it.
  const dev = await uiSignIn(browser, people.dev.email);
  await dev.goto(studio);
  const seen = dev.getByRole("region", { name: /^Diagram AR-/ });
  await expect(seen).toContainText("approved version", { timeout: 60_000 });
  await expect(seen.locator(".react-flow__node")).toHaveCount(4);
  await expect(dev.getByRole("button", { name: "New diagram" })).toHaveCount(0);
  await expect(dev.getByRole("group", { name: "Diagram tools" })).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("the data model drawn in the database designer exports SQL that PostgreSQL accepts", async ({ browser }, info) => {
  test.setTimeout(300_000);
  const { project, tag, people } = await team(browser);
  const page = await uiSignIn(browser, people.asha.email);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(`/projects/${project}/architecture-studio?tab=database`);
  const status = page.getByRole("status").filter({ hasText: "saved as version" });

  // 1. Two entities, each created from the form.
  const fresh = page.getByRole("region", { name: "New entity" });
  const create = async (name: string, holds: string, attributes: [string, string][]) => {
    await page.getByRole("button", { name: "New entity" }).click({ timeout: 60_000 });
    await fresh.getByLabel("Entity name").fill(name);
    await fresh.getByLabel("What it holds").fill(holds);
    for (const [i, [attribute, type]] of attributes.entries()) {
      await fresh.getByRole("button", { name: "Add an attribute" }).click();
      await fresh.getByLabel(`Attribute ${i + 2} name`).fill(attribute);
      await fresh.getByLabel(`Attribute ${i + 2} type`).fill(type);
    }
    await fresh.getByRole("button", { name: "Create the entity" }).click();
    await expect(status).toContainText("saved as version 1", { timeout: 30_000 });
  };
  await create(`Patient ${tag}`, "Someone who books", [["full name", "varchar(120)"], ["email", "text"]]);
  await create(`Booking ${tag}`, "One appointment; it's the patient's", [["patient", "text"], ["starts at", "timestamp"], ["fee", "a fair price"]]);

  // 2. The relationship is drawn from attribute to key, which takes the key's type; saved as version 2.
  await page.getByRole("button", { name: "Arrange" }).click();
  const box = (title: string) => page.locator(".react-flow__node", { hasText: `${title} ${tag}` });
  await page.waitForTimeout(500);  // the view settles
  await box("Booking").locator('.react-flow__handle.source[data-handleid="patient"]').dragTo(
    box("Patient").locator('.react-flow__handle.target[data-handleid="id"]'));
  const booking = page.getByRole("region", { name: /^Entity ENT-/ });
  await expect(booking.getByLabel("Attribute 2 type")).toHaveValue("uuid");
  await expect(booking.getByLabel("Attribute 2 key")).toHaveValue("fk");
  await booking.getByRole("button", { name: "Save as version 2" }).click();
  await expect(status).toContainText("saved as version 2", { timeout: 30_000 });

  // 3. The export says what stands in its way; fixed, it writes the SQL.
  await page.getByRole("button", { name: "PostgreSQL schema" }).click();
  const schema = page.getByRole("region", { name: "PostgreSQL schema" });
  await expect(schema.getByRole("alert")).toContainText("'fee' has the type 'a fair price'", { timeout: 30_000 });
  await box("Booking").click();
  await booking.getByLabel("Attribute 4 type").fill("decimal(8,2)");
  await booking.getByLabel("Indexes").fill("unique patient, starts at");
  await page.screenshot({ path: info.outputPath("erd.png"), fullPage: true });
  await booking.getByRole("button", { name: "Save as version 3" }).click();
  await expect(status).toContainText("saved as version 3", { timeout: 30_000 });
  await page.reload();
  await expect(page.locator(".react-flow__edge")).toHaveCount(1, { timeout: 60_000 });
  await page.getByRole("button", { name: "PostgreSQL schema" }).click();
  await expect(schema).toContainText("CREATE TABLE", { timeout: 30_000 });
  await page.screenshot({ path: info.outputPath("sql.png"), fullPage: true });
  const file = page.waitForEvent("download");
  await schema.getByRole("button", { name: "Download schema.sql" }).click();
  const sql = await readFile((await (await file).path())!, "utf8");

  // 4. PostgreSQL runs the downloaded file, in a schema of its own that is rolled back.
  const db = new Client({ connectionString: process.env.E2E_DATABASE_URL });
  await db.connect();
  try {
    await db.query("begin");
    await db.query(`create schema erd_${tag}`);
    await db.query(`set local search_path to erd_${tag}`);
    await db.query(sql);
    const keys = await db.query("select contype from pg_constraint where connamespace = $1::regnamespace and contype in ('p', 'f') order by 1", [`erd_${tag}`]);
    expect(keys.rows.map((x) => x.contype)).toEqual(["f", "p", "p"]);
  } finally {
    await db.query("rollback");
    await db.end();
  }

  // 5. The entities are reviewed as one package, and a developer then reads the approved model.
  await page.getByRole("button", { name: "Submit 2 for review" }).click();
  await expect(page.getByRole("status").filter({ hasText: "submitted with 2 entities" })).toBeVisible({ timeout: 30_000 });
  const second = await uiSignIn(browser, people.bo.email);
  await second.goto(`/projects/${project}/architecture-studio?tab=reviews`);
  const review = second.getByRole("region", { name: /^Package \d+$/ }).filter({ hasText: `Patient ${tag}` });
  await review.getByRole("button", { name: "Approve" }).click({ timeout: 60_000 });
  await expect(review).toContainText("Approved", { timeout: 30_000 });
  const dev = await uiSignIn(browser, people.dev.email);
  await dev.goto(`/projects/${project}/architecture-studio?tab=database`);
  await expect(dev.locator(".react-flow__node")).toHaveCount(2, { timeout: 60_000 });
  await expect(dev.getByRole("button", { name: "New entity" })).toHaveCount(0);
  await dev.locator(".react-flow__node", { hasText: "Booking" }).click();
  await expect(dev.getByRole("region", { name: /^Entity ENT-/ })).toContainText("starts at");
  expect(errors).toEqual([]);
});
