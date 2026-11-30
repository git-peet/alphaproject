import { expect, test } from "@playwright/test"
import { createUser } from "./utils/privateApi"
import {
  randomEmail,
  randomItemDescription,
  randomPassword,
} from "./utils/random"
import { logInUser } from "./utils/user"

const TRANSCRIPT_MAX_LENGTH = 20_000

const randomConversationTitle = () =>
  `Conversation ${Math.random().toString(36).substring(7)}`

test.describe("Conversations", () => {
  test.use({ storageState: { cookies: [], origins: [] } })
  let email: string
  const password = randomPassword()

  test.beforeAll(async () => {
    email = randomEmail()
    await createUser({ email, password })
  })

  test.beforeEach(async ({ page }) => {
    await logInUser(page, email, password)
    await page.goto("/conversations")
  })

  test("Conversations page is accessible and shows empty state", async ({
    page,
  }) => {
    await expect(
      page.getByRole("heading", { name: "Conversations", exact: true }),
    ).toBeVisible()
    await expect(
      page.getByText("You don't have any conversations yet"),
    ).toBeVisible()
  })

  test("Create a conversation with a transcript", async ({ page }) => {
    const title = randomConversationTitle()
    const transcript = randomItemDescription()

    await page.getByRole("button", { name: "Add Conversation" }).click()
    await page.getByLabel("Title").fill(title)
    await page.getByLabel("Transcript").fill(transcript)
    await page.getByRole("button", { name: "Save" }).click()

    await expect(
      page.getByText("Conversation created successfully"),
    ).toBeVisible()
    await expect(page.getByText(title)).toBeVisible()
  })

  test("Title and transcript are required", async ({ page }) => {
    await page.getByRole("button", { name: "Add Conversation" }).click()
    await page.getByLabel("Title").fill("")
    await page.getByLabel("Title").blur()

    await expect(page.getByText("Title is required")).toBeVisible()

    await page.getByLabel("Transcript").fill("")
    await page.getByLabel("Transcript").blur()

    await expect(page.getByText("Transcript is required")).toBeVisible()
  })

  test("Transcript over the limit is rejected before submission", async ({
    page,
  }) => {
    await page.getByRole("button", { name: "Add Conversation" }).click()
    await page.getByLabel("Title").fill(randomConversationTitle())
    await page
      .getByLabel("Transcript")
      .fill("x".repeat(TRANSCRIPT_MAX_LENGTH + 1))
    await page.getByLabel("Transcript").blur()

    await expect(page.getByText("Transcript is too long")).toBeVisible()
  })

  test("Open a conversation and run triage", async ({ page }) => {
    const title = randomConversationTitle()

    await page.getByRole("button", { name: "Add Conversation" }).click()
    await page.getByLabel("Title").fill(title)
    await page.getByLabel("Transcript").fill("Customer asks about an invoice")
    await page.getByRole("button", { name: "Save" }).click()
    await expect(
      page.getByText("Conversation created successfully"),
    ).toBeVisible()

    await page.getByRole("link", { name: `Open ${title}` }).click()
    await expect(page.getByRole("heading", { name: title })).toBeVisible()
    await expect(page.getByText("Customer asks about an invoice")).toBeVisible()
    await expect(
      page.getByText("No triage yet. Run triage", { exact: false }),
    ).toBeVisible()

    await page.getByRole("button", { name: "Run triage" }).click()

    await expect(page.getByText("Triage completed")).toBeVisible()
    await expect(page.getByText("Fake triage summary")).toBeVisible()
    // The result fields live in the triage description list; the history list
    // below repeats intent and sentiment for each revision.
    const result = page.locator("dl")
    await expect(result.getByText("general", { exact: true })).toBeVisible()
    await expect(result.getByText("neutral", { exact: true })).toBeVisible()
    await expect(
      result.getByText("Review the conversation", { exact: true }),
    ).toBeVisible()

    await page.reload()
    await expect(page.getByText("Fake triage summary")).toBeVisible()
  })

  test("Delete a conversation", async ({ page }) => {
    const title = randomConversationTitle()

    await page.getByRole("button", { name: "Add Conversation" }).click()
    await page.getByLabel("Title").fill(title)
    await page.getByLabel("Transcript").fill("Short transcript")
    await page.getByRole("button", { name: "Save" }).click()
    await expect(page.getByText(title)).toBeVisible()

    await page.getByRole("link", { name: `Open ${title}` }).click()
    await page.getByRole("button", { name: "Delete Conversation" }).click()
    await page.getByRole("button", { name: "Delete", exact: true }).click()

    await expect(
      page.getByText("The conversation was deleted successfully"),
    ).toBeVisible()
    await expect(
      page.getByRole("heading", { name: "Conversations", exact: true }),
    ).toBeVisible()
    await expect(page.getByText(title)).not.toBeVisible()
  })
})

test.describe("Conversation privacy", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  test("Another user's conversation is not exposed", async ({
    page,
    browser,
  }) => {
    const ownerEmail = randomEmail()
    const otherEmail = randomEmail()
    const ownerPassword = randomPassword()
    const otherPassword = randomPassword()
    await createUser({ email: ownerEmail, password: ownerPassword })
    await createUser({ email: otherEmail, password: otherPassword })

    await logInUser(page, ownerEmail, ownerPassword)
    await page.goto("/conversations")

    const title = randomConversationTitle()
    await page.getByRole("button", { name: "Add Conversation" }).click()
    await page.getByLabel("Title").fill(title)
    await page.getByLabel("Transcript").fill("Private owner transcript")
    await page.getByRole("button", { name: "Save" }).click()
    await page.getByRole("link", { name: `Open ${title}` }).click()
    await expect(page.getByRole("heading", { name: title })).toBeVisible()

    const conversationUrl = page.url()

    const otherContext = await browser.newContext()
    const otherPage = await otherContext.newPage()
    await logInUser(otherPage, otherEmail, otherPassword)
    await otherPage.goto(conversationUrl)

    // The template logs out on 403, so the other user never sees the content.
    await otherPage.waitForURL(/\/login$/)
    await expect(otherPage.getByText(title)).not.toBeVisible()
    await expect(
      otherPage.getByText("Private owner transcript"),
    ).not.toBeVisible()

    await otherContext.close()
  })
})

test.describe("Conversation search and pagination", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  const apiBase = () => process.env.VITE_API_URL ?? ""

  const seedConversations = async (
    request: import("@playwright/test").APIRequestContext,
    email: string,
    password: string,
    titles: string[],
  ) => {
    const tokenResponse = await request.post(
      `${apiBase()}/api/v1/login/access-token`,
      { form: { username: email, password } },
    )
    expect(tokenResponse.ok()).toBeTruthy()
    const { access_token } = await tokenResponse.json()

    for (const title of titles) {
      const created = await request.post(`${apiBase()}/api/v1/conversations/`, {
        headers: { Authorization: `Bearer ${access_token}` },
        data: { title, transcript: "Seeded transcript" },
      })
      expect(created.ok()).toBeTruthy()
    }
  }

  test("Search narrows the list and shows a no-match state", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    await seedConversations(request, email, password, [
      "Invoice alpha",
      "Invoice beta",
      "Shipping question",
    ])
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await page.getByLabel("Search conversations").fill("INVOICE")
    await page.getByRole("button", { name: "Search" }).click()

    await expect(page.getByText("Invoice alpha")).toBeVisible()
    await expect(page.getByText("Invoice beta")).toBeVisible()
    await expect(page.getByText("Shipping question")).not.toBeVisible()
    await expect(
      page.getByText("Showing 1 to 2 of 2 conversations"),
    ).toBeVisible()

    await page.getByLabel("Search conversations").fill("zzz no match")
    await page.getByRole("button", { name: "Search" }).click()

    await expect(
      page.getByText("No conversations match your search"),
    ).toBeVisible()
    await expect(page.getByText("Invoice alpha")).not.toBeVisible()
  })

  test("Clearing search restores the full list", async ({ page, request }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    await seedConversations(request, email, password, [
      "Kept by clear",
      "Other subject",
    ])
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await page.getByLabel("Search conversations").fill("kept")
    await page.getByRole("button", { name: "Search" }).click()
    await expect(page.getByText("Other subject")).not.toBeVisible()

    await page.getByRole("button", { name: "Clear" }).click()

    await expect(page.getByText("Kept by clear")).toBeVisible()
    await expect(page.getByText("Other subject")).toBeVisible()
    await expect(
      page.getByText("Showing 1 to 2 of 2 conversations"),
    ).toBeVisible()
  })

  test("Pagination moves to the next page and resets on a new search", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    const titles = Array.from(
      { length: 12 },
      (_, index) => `Bulk item ${index}`,
    )
    await seedConversations(request, email, password, titles)
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await expect(
      page.getByText("Showing 1 to 10 of 12 conversations"),
    ).toBeVisible()
    await expect(page.getByRole("button", { name: "Previous" })).toBeDisabled()

    await page.getByRole("button", { name: "Next" }).click()

    await expect(
      page.getByText("Showing 11 to 12 of 12 conversations"),
    ).toBeVisible()
    await expect(page.getByRole("button", { name: "Next" })).toBeDisabled()
    await expect(page.getByRole("button", { name: "Previous" })).toBeEnabled()

    await page.getByRole("button", { name: "Previous" }).click()
    await expect(
      page.getByText("Showing 1 to 10 of 12 conversations"),
    ).toBeVisible()

    await page.getByRole("button", { name: "Next" }).click()
    await expect(
      page.getByText("Showing 11 to 12 of 12 conversations"),
    ).toBeVisible()

    await page.getByLabel("Search conversations").fill("Bulk item 11")
    await page.getByRole("button", { name: "Search" }).click()

    await expect(
      page.getByText("Showing 1 to 1 of 1 conversations"),
    ).toBeVisible()
    await expect(page.getByRole("button", { name: "Previous" })).toBeDisabled()
  })
})

test.describe("Conversation export", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  const seedConversation = async (
    request: import("@playwright/test").APIRequestContext,
    email: string,
    password: string,
    title: string,
  ): Promise<string> => {
    const apiBase = process.env.VITE_API_URL ?? ""
    const tokenResponse = await request.post(
      `${apiBase}/api/v1/login/access-token`,
      { form: { username: email, password } },
    )
    expect(tokenResponse.ok()).toBeTruthy()
    const { access_token } = await tokenResponse.json()
    const created = await request.post(`${apiBase}/api/v1/conversations/`, {
      headers: { Authorization: `Bearer ${access_token}` },
      data: { title, transcript: "Exported transcript" },
    })
    expect(created.ok()).toBeTruthy()
    const body = await created.json()
    return body.id as string
  }

  test("Export downloads a documented JSON document", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const title = randomConversationTitle()
    await createUser({ email, password })
    const conversationId = await seedConversation(
      request,
      email,
      password,
      title,
    )
    await logInUser(page, email, password)
    await page.goto(`/conversations/${conversationId}`)

    const downloadPromise = page.waitForEvent("download")
    await page.getByRole("button", { name: "Export" }).click()
    const download = await downloadPromise

    expect(download.suggestedFilename()).toBe(
      `conversation-${conversationId}.json`,
    )

    const stream = await download.createReadStream()
    const chunks: Buffer[] = []
    for await (const chunk of stream) {
      chunks.push(Buffer.from(chunk))
    }
    const document = JSON.parse(Buffer.concat(chunks).toString("utf-8"))

    expect(document.format).toBe("conversation-export")
    expect(document.version).toBe(1)
    expect(Object.keys(document).sort()).toEqual(
      ["conversation", "exported_at", "format", "triage", "version"].sort(),
    )
    expect(document.conversation.title).toBe(title)
    expect(document.conversation.transcript).toBe("Exported transcript")
    expect(document.triage).toBeNull()
    expect(JSON.stringify(document)).not.toContain("owner_id")
  })

  test("A rejected export shows an error and downloads nothing", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    const conversationId = await seedConversation(
      request,
      email,
      password,
      randomConversationTitle(),
    )
    await logInUser(page, email, password)
    await page.goto(`/conversations/${conversationId}`)

    await page.route(`**/conversations/${conversationId}/export`, (route) =>
      route.fulfill({
        status: 413,
        contentType: "application/json",
        body: JSON.stringify({
          detail: "This conversation is too large to export",
        }),
      }),
    )

    await page.getByRole("button", { name: "Export" }).click()

    await expect(
      page.getByText("This conversation is too large to export"),
    ).toBeVisible()
  })
})

test.describe("Triage feedback", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  const apiBase = () => process.env.VITE_API_URL ?? ""

  const seedTriagedConversation = async (
    request: import("@playwright/test").APIRequestContext,
    email: string,
    password: string,
    title: string,
    triage: boolean,
  ): Promise<string> => {
    const tokenResponse = await request.post(
      `${apiBase()}/api/v1/login/access-token`,
      { form: { username: email, password } },
    )
    expect(tokenResponse.ok()).toBeTruthy()
    const { access_token } = await tokenResponse.json()
    const headers = { Authorization: `Bearer ${access_token}` }

    const created = await request.post(`${apiBase()}/api/v1/conversations/`, {
      headers,
      data: { title, transcript: "Feedback transcript" },
    })
    expect(created.ok()).toBeTruthy()
    const body = await created.json()

    if (triage) {
      const triaged = await request.post(
        `${apiBase()}/api/v1/conversations/${body.id}/triage`,
        { headers },
      )
      expect(triaged.ok()).toBeTruthy()
    }

    return body.id as string
  }

  test("Rate, replace, and clear feedback on a triage result", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    const conversationId = await seedTriagedConversation(
      request,
      email,
      password,
      randomConversationTitle(),
      true,
    )
    await logInUser(page, email, password)
    await page.goto(`/conversations/${conversationId}`)

    await expect(page.getByText("Fake triage summary")).toBeVisible()
    await expect(page.getByText("Was this triage useful?")).toBeVisible()

    await page.getByRole("button", { name: "Helpful", exact: true }).click()
    await expect(page.getByText("Feedback saved")).toBeVisible()
    await expect(
      page.getByText("Your feedback on this result: Helpful"),
    ).toBeVisible()

    await page.getByRole("button", { name: "Not helpful", exact: true }).click()
    await expect(
      page.getByText("Your feedback on this result: Not helpful"),
    ).toBeVisible()
    await expect(page.getByText("Fake triage summary")).toBeVisible()

    await page.getByRole("button", { name: "Clear feedback" }).click()
    await expect(page.getByText("Feedback cleared")).toBeVisible()
    await expect(page.getByText("Your feedback on this result")).toHaveCount(0)
    await expect(
      page.getByText("It is not sent to any external service."),
    ).toBeVisible()
  })

  test("Feedback controls are hidden without a triage result", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    const conversationId = await seedTriagedConversation(
      request,
      email,
      password,
      randomConversationTitle(),
      false,
    )
    await logInUser(page, email, password)
    await page.goto(`/conversations/${conversationId}`)

    await expect(page.getByText("No triage yet. Run triage")).toBeVisible()
    await expect(
      page.getByRole("button", { name: "Helpful", exact: true }),
    ).toHaveCount(0)
    await expect(
      page.getByRole("button", { name: "Clear feedback" }),
    ).toHaveCount(0)
  })
})

test.describe("Conversation archive and restore", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  const apiBase = () => process.env.VITE_API_URL ?? ""

  const seedConversation = async (
    request: import("@playwright/test").APIRequestContext,
    email: string,
    password: string,
    title: string,
  ): Promise<{ id: string; token: string }> => {
    const tokenResponse = await request.post(
      `${apiBase()}/api/v1/login/access-token`,
      { form: { username: email, password } },
    )
    expect(tokenResponse.ok()).toBeTruthy()
    const { access_token } = await tokenResponse.json()
    const created = await request.post(`${apiBase()}/api/v1/conversations/`, {
      headers: { Authorization: `Bearer ${access_token}` },
      data: { title, transcript: "Archivable transcript" },
    })
    expect(created.ok()).toBeTruthy()
    const body = await created.json()
    return { id: body.id as string, token: access_token as string }
  }

  test("Archive hides a conversation and restore brings it back", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const title = randomConversationTitle()
    await createUser({ email, password })
    await seedConversation(request, email, password, title)
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await expect(page.getByText(title)).toBeVisible()

    await page.getByRole("link", { name: `Open ${title}` }).click()
    await expect(page.getByRole("heading", { name: title })).toBeVisible()

    await page.getByRole("button", { name: "Archive", exact: true }).click()
    await expect(page.getByText("Conversation archived")).toBeVisible()
    await page.waitForURL(/\/conversations$/)
    await expect(
      page.getByRole("heading", { name: "Conversations", exact: true }),
    ).toBeVisible()
    await expect(page.getByText(title)).toHaveCount(0)

    await page.getByRole("button", { name: "Archived", exact: true }).click()
    await expect(page.getByText(title)).toBeVisible()

    await page.getByRole("link", { name: `Open ${title}` }).click()
    await expect(page.getByRole("heading", { name: title })).toBeVisible()
    await expect(page.getByText("Archived", { exact: true })).toBeVisible()
    await expect(
      page.getByText("Restore this conversation to run triage again."),
    ).toBeVisible()
    await expect(page.getByRole("button", { name: "Run triage" })).toHaveCount(
      0,
    )

    await page.getByRole("button", { name: "Restore", exact: true }).click()
    await expect(page.getByText("Conversation restored")).toBeVisible()
    await expect(
      page.getByRole("button", { name: "Archive", exact: true }),
    ).toBeVisible()
    await expect(
      page.getByText("Restore this conversation to run triage again."),
    ).toHaveCount(0)

    await page.goto("/conversations")
    await expect(page.getByText(title)).toBeVisible()
  })

  test("Archived conversations are excluded from the active list by default", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const title = randomConversationTitle()
    await createUser({ email, password })
    const seeded = await seedConversation(request, email, password, title)
    const archived = await request.post(
      `${apiBase()}/api/v1/conversations/${seeded.id}/archive`,
      { headers: { Authorization: `Bearer ${seeded.token}` } },
    )
    expect(archived.ok()).toBeTruthy()

    await logInUser(page, email, password)
    await page.goto("/conversations")

    await expect(
      page.getByText("You don't have any conversations yet"),
    ).toBeVisible()
    await expect(page.getByText(title)).toHaveCount(0)

    await page.getByRole("button", { name: "Archived", exact: true }).click()
    await expect(page.getByText(title)).toBeVisible()

    await page.goto(`/conversations/${seeded.id}`)
    await expect(
      page.getByText("Restore this conversation to run triage again."),
    ).toBeVisible()
  })
})

const randomTagName = () => `tag ${Math.random().toString(36).substring(2, 8)}`

test.describe("Conversation tags", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  const apiBase = () => process.env.VITE_API_URL ?? ""

  const seedTaggedConversation = async (
    request: import("@playwright/test").APIRequestContext,
    email: string,
    password: string,
    title: string,
    tags: string[],
  ): Promise<{ id: string; token: string }> => {
    const tokenResponse = await request.post(
      `${apiBase()}/api/v1/login/access-token`,
      { form: { username: email, password } },
    )
    expect(tokenResponse.ok()).toBeTruthy()
    const { access_token } = await tokenResponse.json()
    const created = await request.post(`${apiBase()}/api/v1/conversations/`, {
      headers: { Authorization: `Bearer ${access_token}` },
      data: { title, transcript: "Tagged transcript" },
    })
    expect(created.ok()).toBeTruthy()
    const body = await created.json()
    if (tags.length > 0) {
      const tagged = await request.put(
        `${apiBase()}/api/v1/conversations/${body.id}/tags`,
        {
          headers: { Authorization: `Bearer ${access_token}` },
          data: { tags },
        },
      )
      expect(tagged.ok()).toBeTruthy()
    }
    return { id: body.id as string, token: access_token as string }
  }

  test("Add and remove a tag, then filter the list by it", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const taggedTitle = randomConversationTitle()
    const otherTitle = randomConversationTitle()
    const tag = randomTagName()
    await createUser({ email, password })
    const seeded = await seedTaggedConversation(
      request,
      email,
      password,
      taggedTitle,
      [],
    )
    await seedTaggedConversation(request, email, password, otherTitle, [])
    await logInUser(page, email, password)
    await page.goto(`/conversations/${seeded.id}`)

    await expect(page.getByText("No tags yet")).toBeVisible()
    await page.getByLabel("Add a tag").fill(tag)
    await page.getByRole("button", { name: "Add", exact: true }).click()
    await expect(page.getByText(tag, { exact: true })).toBeVisible()

    await page.goto("/conversations")
    await expect(page.getByText(taggedTitle)).toBeVisible()
    await expect(page.getByText(otherTitle)).toBeVisible()

    await page.getByRole("button", { name: `Filter by tag ${tag}` }).click()
    await expect(page.getByText(taggedTitle)).toBeVisible()
    await expect(page.getByText(otherTitle)).toHaveCount(0)

    await page.goto(`/conversations/${seeded.id}`)
    await page.getByRole("button", { name: `Remove tag ${tag}` }).click()
    await expect(page.getByText("No tags yet")).toBeVisible()

    await page.goto("/conversations")
    await expect(
      page.getByRole("button", { name: `Filter by tag ${tag}` }),
    ).toHaveCount(0)
    await expect(page.getByText(taggedTitle)).toBeVisible()
    await expect(page.getByText(otherTitle)).toBeVisible()
  })

  test("Two selected tags narrow the list to conversations carrying both", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const workTag = randomTagName()
    const urgentTag = randomTagName()
    const bothTitle = randomConversationTitle()
    const workOnlyTitle = randomConversationTitle()
    const urgentOnlyTitle = randomConversationTitle()
    await createUser({ email, password })
    await seedTaggedConversation(request, email, password, bothTitle, [
      workTag,
      urgentTag,
    ])
    await seedTaggedConversation(request, email, password, workOnlyTitle, [
      workTag,
    ])
    await seedTaggedConversation(request, email, password, urgentOnlyTitle, [
      urgentTag,
    ])
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await page.getByRole("button", { name: `Filter by tag ${workTag}` }).click()
    await expect(page.getByText(bothTitle)).toBeVisible()
    await expect(page.getByText(workOnlyTitle)).toBeVisible()
    await expect(page.getByText(urgentOnlyTitle)).toHaveCount(0)

    await page
      .getByRole("button", { name: `Filter by tag ${urgentTag}` })
      .click()
    await expect(page.getByText(bothTitle)).toBeVisible()
    await expect(page.getByText(workOnlyTitle)).toHaveCount(0)
    await expect(page.getByText(urgentOnlyTitle)).toHaveCount(0)

    await page.getByRole("button", { name: "All tags", exact: true }).click()
    await expect(page.getByText(bothTitle)).toBeVisible()
    await expect(page.getByText(workOnlyTitle)).toBeVisible()
    await expect(page.getByText(urgentOnlyTitle)).toBeVisible()
  })
})

test.describe("Conversation import", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  const apiBase = () => process.env.VITE_API_URL ?? ""

  // Produce a real export document, then delete the conversation so the import
  // has something to restore.
  const seedExport = async (
    request: import("@playwright/test").APIRequestContext,
    email: string,
    password: string,
    title: string,
  ): Promise<{ document: unknown; id: string }> => {
    const tokenResponse = await request.post(
      `${apiBase()}/api/v1/login/access-token`,
      { form: { username: email, password } },
    )
    expect(tokenResponse.ok()).toBeTruthy()
    const { access_token } = await tokenResponse.json()
    const headers = { Authorization: `Bearer ${access_token}` }
    const created = await request.post(`${apiBase()}/api/v1/conversations/`, {
      headers,
      data: { title, transcript: "Imported transcript body" },
    })
    expect(created.ok()).toBeTruthy()
    const { id } = await created.json()
    const exported = await request.get(
      `${apiBase()}/api/v1/conversations/${id}/export`,
      { headers },
    )
    expect(exported.ok()).toBeTruthy()
    const document = await exported.json()
    const deleted = await request.delete(
      `${apiBase()}/api/v1/conversations/${id}`,
      { headers },
    )
    expect(deleted.ok()).toBeTruthy()
    return { document, id: id as string }
  }

  const upload = async (
    page: import("@playwright/test").Page,
    document: unknown,
  ) => {
    await page.getByLabel("Import conversation file").setInputFiles({
      name: "conversation.json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(document)),
    })
  }

  test("Import restores an exported conversation", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const title = randomConversationTitle()
    await createUser({ email, password })
    const { document } = await seedExport(request, email, password, title)
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await expect(
      page.getByText("You don't have any conversations yet"),
    ).toBeVisible()

    await upload(page, document)

    await expect(page.getByText("Conversation imported")).toBeVisible()
    await expect(page.getByText(title)).toBeVisible()
  })

  test("Importing the same document twice reports it already exists", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const title = randomConversationTitle()
    await createUser({ email, password })
    const { document } = await seedExport(request, email, password, title)
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await upload(page, document)
    await expect(page.getByText("Conversation imported")).toBeVisible()
    await expect(page.getByText(title)).toBeVisible()

    await upload(page, document)
    await expect(page.getByText("Conversation already imported")).toBeVisible()
    await expect(page.getByText(title)).toHaveCount(1)
  })

  test("An invalid document is rejected without creating a conversation", async ({
    page,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    await createUser({ email, password })
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await upload(page, { format: "conversation-export", version: 99 })

    await expect(page.getByText("Invalid import document")).toBeVisible()
    await expect(
      page.getByText("You don't have any conversations yet"),
    ).toBeVisible()
  })
})

test.describe("Triage result history", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  test("Re-triage appends a revision and keeps the old rating", async ({
    page,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const title = randomConversationTitle()
    await createUser({ email, password })
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await page.getByRole("button", { name: "Add Conversation" }).click()
    await page.getByLabel("Title").fill(title)
    await page.getByLabel("Transcript").fill(randomItemDescription())
    await page.getByRole("button", { name: "Save" }).click()
    await expect(page.getByText(title)).toBeVisible()

    await page.getByRole("link", { name: `Open ${title}` }).click()
    await expect(page.getByRole("heading", { name: title })).toBeVisible()
    const history = page.locator("ol")
    await expect(page.getByText("No triage history yet")).toBeVisible()

    await page.getByRole("button", { name: "Run triage" }).click()
    await expect(history.getByText("Revision 1", { exact: true })).toBeVisible()
    await expect(history.getByText("Current", { exact: true })).toHaveCount(1)
    await expect(history.getByText("Helpful", { exact: true })).toHaveCount(0)

    await page.getByRole("button", { name: "Helpful", exact: true }).click()
    await expect(page.getByText("Feedback saved")).toBeVisible()
    await expect(history.getByText("Helpful", { exact: true })).toHaveCount(1)

    await page.getByRole("button", { name: "Run triage" }).click()
    await expect(history.getByText("Revision 2", { exact: true })).toBeVisible()
    await expect(history.getByText("Revision 1", { exact: true })).toBeVisible()
    await expect(history.getByText("Current", { exact: true })).toHaveCount(1)
    await expect(history.getByText("Helpful", { exact: true })).toHaveCount(1)

    const currentRow = history.locator("li").first()
    await expect(
      currentRow.getByText("Revision 2", { exact: true }),
    ).toBeVisible()
    await expect(currentRow.getByText("Helpful", { exact: true })).toHaveCount(
      0,
    )
  })
})

test.describe("Conversation triage filter", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  const apiBase = () => process.env.VITE_API_URL ?? ""

  const seedConversations = async (
    request: import("@playwright/test").APIRequestContext,
    email: string,
    password: string,
    titles: { triaged: string; untriaged: string },
  ): Promise<{ triagedId: string; token: string }> => {
    const tokenResponse = await request.post(
      `${apiBase()}/api/v1/login/access-token`,
      { form: { username: email, password } },
    )
    expect(tokenResponse.ok()).toBeTruthy()
    const { access_token } = await tokenResponse.json()
    const headers = { Authorization: `Bearer ${access_token}` }

    const triaged = await request.post(`${apiBase()}/api/v1/conversations/`, {
      headers,
      data: { title: titles.triaged, transcript: "Triaged transcript" },
    })
    expect(triaged.ok()).toBeTruthy()
    const triagedId = (await triaged.json()).id as string

    const untriaged = await request.post(`${apiBase()}/api/v1/conversations/`, {
      headers,
      data: { title: titles.untriaged, transcript: "Untriaged transcript" },
    })
    expect(untriaged.ok()).toBeTruthy()

    const ran = await request.post(
      `${apiBase()}/api/v1/conversations/${triagedId}/triage`,
      { headers },
    )
    expect(ran.ok()).toBeTruthy()

    return { triagedId, token: access_token as string }
  }

  test("Filters by triage presence and composes with the lifecycle toggle", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const titles = {
      triaged: randomConversationTitle(),
      untriaged: randomConversationTitle(),
    }
    await createUser({ email, password })
    const { triagedId, token } = await seedConversations(
      request,
      email,
      password,
      titles,
    )
    await logInUser(page, email, password)
    await page.goto("/conversations")

    await expect(page.getByText(titles.triaged)).toBeVisible()
    await expect(page.getByText(titles.untriaged)).toBeVisible()

    await page.getByRole("button", { name: "Triaged", exact: true }).click()
    await expect(page.getByText(titles.triaged)).toBeVisible()
    await expect(page.getByText(titles.untriaged)).toHaveCount(0)

    await page.getByRole("button", { name: "Not triaged", exact: true }).click()
    await expect(page.getByText(titles.untriaged)).toBeVisible()
    await expect(page.getByText(titles.triaged)).toHaveCount(0)

    await page
      .getByRole("group", { name: "Triage filter" })
      .getByRole("button", { name: "Any", exact: true })
      .click()
    await expect(page.getByText(titles.triaged)).toBeVisible()
    await expect(page.getByText(titles.untriaged)).toBeVisible()

    // Compose the triage filter with the archived slice.
    await page.getByRole("button", { name: "Triaged", exact: true }).click()
    const archived = await request.post(
      `${apiBase()}/api/v1/conversations/${triagedId}/archive`,
      { headers: { Authorization: `Bearer ${token}` } },
    )
    expect(archived.ok()).toBeTruthy()

    // Switch the lifecycle slice (a new query key) so the archived conversation
    // is fetched, then come back to the active slice where it must be gone.
    await page.getByRole("button", { name: "Archived", exact: true }).click()
    await expect(page.getByText(titles.triaged)).toBeVisible()
    await expect(page.getByText(titles.untriaged)).toHaveCount(0)

    await page.getByRole("button", { name: "Active", exact: true }).click()
    await expect(page.getByText(titles.triaged)).toHaveCount(0)
    await expect(page.getByText(titles.untriaged)).toHaveCount(0)
  })
})

test.describe("Conversation feedback filter", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  const apiBase = () => process.env.VITE_API_URL ?? ""

  const seedFeedbackConversations = async (
    request: import("@playwright/test").APIRequestContext,
    email: string,
    password: string,
    titles: { rated: string; triagedUnrated: string; untriaged: string },
  ): Promise<{ ratedId: string; token: string }> => {
    const tokenResponse = await request.post(
      `${apiBase()}/api/v1/login/access-token`,
      { form: { username: email, password } },
    )
    expect(tokenResponse.ok()).toBeTruthy()
    const { access_token } = await tokenResponse.json()
    const headers = { Authorization: `Bearer ${access_token}` }

    const create = async (title: string) => {
      const response = await request.post(
        `${apiBase()}/api/v1/conversations/`,
        {
          headers,
          data: { title, transcript: "Feedback filter transcript" },
        },
      )
      expect(response.ok()).toBeTruthy()
      return (await response.json()).id as string
    }

    const ratedId = await create(titles.rated)
    const triagedUnratedId = await create(titles.triagedUnrated)
    await create(titles.untriaged)

    for (const id of [ratedId, triagedUnratedId]) {
      const triaged = await request.post(
        `${apiBase()}/api/v1/conversations/${id}/triage`,
        { headers },
      )
      expect(triaged.ok()).toBeTruthy()
    }

    const rated = await request.put(
      `${apiBase()}/api/v1/conversations/${ratedId}/triage/feedback`,
      { headers, data: { feedback: "helpful" } },
    )
    expect(rated.ok()).toBeTruthy()

    return { ratedId, token: access_token as string }
  }

  test("Filters by feedback presence and composes with the triage filter", async ({
    page,
    request,
  }) => {
    const email = randomEmail()
    const password = randomPassword()
    const titles = {
      rated: randomConversationTitle(),
      triagedUnrated: randomConversationTitle(),
      untriaged: randomConversationTitle(),
    }
    await createUser({ email, password })
    const { ratedId, token } = await seedFeedbackConversations(
      request,
      email,
      password,
      titles,
    )
    await logInUser(page, email, password)
    await page.goto("/conversations")

    const feedbackFilter = page.getByRole("group", { name: "Feedback filter" })
    const triageFilter = page.getByRole("group", { name: "Triage filter" })

    for (const title of Object.values(titles)) {
      await expect(page.getByText(title)).toBeVisible()
    }

    await feedbackFilter
      .getByRole("button", { name: "Feedback", exact: true })
      .click()
    await expect(page.getByText(titles.rated)).toBeVisible()
    await expect(page.getByText(titles.triagedUnrated)).toHaveCount(0)
    await expect(page.getByText(titles.untriaged)).toHaveCount(0)

    await feedbackFilter
      .getByRole("button", { name: "No feedback", exact: true })
      .click()
    await expect(page.getByText(titles.rated)).toHaveCount(0)
    await expect(page.getByText(titles.triagedUnrated)).toBeVisible()
    await expect(page.getByText(titles.untriaged)).toBeVisible()

    await feedbackFilter
      .getByRole("button", { name: "Any", exact: true })
      .click()
    for (const title of Object.values(titles)) {
      await expect(page.getByText(title)).toBeVisible()
    }

    // Compose with the triage filter: feedback implies a revision, so the
    // rated conversation survives and the untriaged one drops out.
    await feedbackFilter
      .getByRole("button", { name: "Feedback", exact: true })
      .click()
    await triageFilter
      .getByRole("button", { name: "Triaged", exact: true })
      .click()
    await expect(page.getByText(titles.rated)).toBeVisible()
    await expect(page.getByText(titles.triagedUnrated)).toHaveCount(0)
    await expect(page.getByText(titles.untriaged)).toHaveCount(0)

    await feedbackFilter
      .getByRole("button", { name: "No feedback", exact: true })
      .click()
    await expect(page.getByText(titles.rated)).toHaveCount(0)
    await expect(page.getByText(titles.triagedUnrated)).toBeVisible()
    await expect(page.getByText(titles.untriaged)).toHaveCount(0)

    // Clearing the rating moves the conversation back to "No feedback".
    // Reload first so the list refetches instead of reusing the cached slice
    // from before the rating was cleared.
    const cleared = await request.delete(
      `${apiBase()}/api/v1/conversations/${ratedId}/triage/feedback`,
      { headers: { Authorization: `Bearer ${token}` } },
    )
    expect(cleared.ok()).toBeTruthy()
    await page.reload()

    await feedbackFilter
      .getByRole("button", { name: "Feedback", exact: true })
      .click()
    for (const title of Object.values(titles)) {
      await expect(page.getByText(title)).toHaveCount(0)
    }

    await feedbackFilter
      .getByRole("button", { name: "No feedback", exact: true })
      .click()
    for (const title of Object.values(titles)) {
      await expect(page.getByText(title)).toBeVisible()
    }
  })
})
