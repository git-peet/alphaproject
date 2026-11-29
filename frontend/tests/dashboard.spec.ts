import { expect, test } from "@playwright/test"

import { createUser } from "./utils/privateApi"
import { randomEmail, randomPassword } from "./utils/random"
import { logInUser } from "./utils/user"

const apiBase = () => process.env.VITE_API_URL ?? ""

const metricCard = (page: import("@playwright/test").Page, label: string) =>
  page
    .locator('[data-slot="card"]')
    .filter({ has: page.getByText(label, { exact: true }) })

const seedSession = async (
  request: import("@playwright/test").APIRequestContext,
  email: string,
  password: string,
): Promise<{ token: string }> => {
  const tokenResponse = await request.post(
    `${apiBase()}/api/v1/login/access-token`,
    { form: { username: email, password } },
  )
  expect(tokenResponse.ok()).toBeTruthy()
  const { access_token } = await tokenResponse.json()
  return { token: access_token as string }
}

test.describe("Dashboard summary", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  test("An empty account shows zero counts and the empty state", async ({
    page,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    await logInUser(page, email, password)

    await page.goto("/")

    await expect(page.getByText("Nothing here yet.")).toBeVisible()
    for (const label of [
      "Items",
      "Conversations",
      "Active conversations",
      "Archived conversations",
      "Tags",
      "Triage revisions",
      "Feedback given",
    ]) {
      await expect(metricCard(page, label)).toBeVisible()
      await expect(metricCard(page, label)).toContainText("0")
    }
  })

  test("Counts reflect the signed-in user's own activity", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    const { token } = await seedSession(request, email, password)
    const headers = { Authorization: `Bearer ${token}` }

    const active = await request.post(`${apiBase()}/api/v1/conversations/`, {
      headers,
      data: { title: "Active conversation", transcript: "Active body" },
    })
    expect(active.ok()).toBeTruthy()
    const activeId = (await active.json()).id

    const archived = await request.post(`${apiBase()}/api/v1/conversations/`, {
      headers,
      data: { title: "Archived conversation", transcript: "Archived body" },
    })
    expect(archived.ok()).toBeTruthy()
    const archivedId = (await archived.json()).id
    expect(
      (
        await request.post(
          `${apiBase()}/api/v1/conversations/${archivedId}/archive`,
          { headers },
        )
      ).ok(),
    ).toBeTruthy()

    expect(
      (
        await request.put(
          `${apiBase()}/api/v1/conversations/${activeId}/tags`,
          { headers, data: { tags: ["dashboard"] } },
        )
      ).ok(),
    ).toBeTruthy()

    expect(
      (
        await request.post(
          `${apiBase()}/api/v1/conversations/${activeId}/triage`,
          { headers },
        )
      ).ok(),
    ).toBeTruthy()
    expect(
      (
        await request.put(
          `${apiBase()}/api/v1/conversations/${activeId}/triage/feedback`,
          { headers, data: { feedback: "helpful" } },
        )
      ).ok(),
    ).toBeTruthy()

    await logInUser(page, email, password)
    await page.goto("/")

    await expect(page.getByText("Nothing here yet.")).toHaveCount(0)
    await expect(metricCard(page, "Items")).toContainText("0")
    await expect(metricCard(page, "Conversations")).toContainText("2")
    await expect(metricCard(page, "Active conversations")).toContainText("1")
    await expect(metricCard(page, "Archived conversations")).toContainText("1")
    await expect(metricCard(page, "Tags")).toContainText("1")
    await expect(metricCard(page, "Triage revisions")).toContainText("1")
    await expect(metricCard(page, "Feedback given")).toContainText("1")
  })

  test("A failed summary shows the error state and Retry recovers", async ({
    page,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })

    // Intercept before the first dashboard load: logging in lands on "/", which
    // is where the summary request fires.
    await page.route("**/api/v1/dashboard/summary", (route) =>
      route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ detail: "boom" }),
      }),
    )

    await logInUser(page, email, password)
    await expect(page.getByText("Could not load your dashboard")).toBeVisible()

    await page.unroute("**/api/v1/dashboard/summary")
    await page.getByRole("button", { name: "Retry" }).click()

    await expect(page.getByText("Nothing here yet.")).toBeVisible()
    await expect(metricCard(page, "Items")).toBeVisible()
  })
})
