import { useSuspenseQuery } from "@tanstack/react-query"
import { createFileRoute, Outlet, useMatchRoute } from "@tanstack/react-router"
import { ChevronLeft, ChevronRight, MessagesSquare } from "lucide-react"
import { Suspense, useState } from "react"

import { ConversationsService } from "@/client"
import { DataTable } from "@/components/Common/DataTable"
import AddConversation from "@/components/Conversations/AddConversation"
import ConversationSearch from "@/components/Conversations/ConversationSearch"
import { columns } from "@/components/Conversations/columns"
import ImportConversation from "@/components/Conversations/ImportConversation"
import TagFilter from "@/components/Conversations/TagFilter"
import PendingConversations from "@/components/Pending/PendingConversations"
import { Button } from "@/components/ui/button"
import useAuth from "@/hooks/useAuth"

const PAGE_SIZE = 10

interface EmptyStateFilters {
  search: string
  tags: string[]
  hasTriage: "any" | "triaged" | "untriaged"
  hasFeedback: "any" | "feedback" | "none"
  archived: boolean
}

function emptyStateTitle({
  search,
  tags,
  hasTriage,
  hasFeedback,
  archived,
}: EmptyStateFilters): string {
  if (search) {
    return "No conversations match your search"
  }
  if (tags.length > 0) {
    return "No conversations carry all of these tags"
  }
  if (hasTriage !== "any") {
    return hasTriage === "triaged"
      ? "No conversations have been triaged"
      : "Every conversation here has been triaged"
  }
  if (hasFeedback !== "any") {
    return hasFeedback === "feedback"
      ? "No conversations have feedback yet"
      : "Every conversation here has feedback"
  }
  return archived
    ? "No archived conversations"
    : "You don't have any conversations yet"
}

function emptyStateDescription({
  search,
  tags,
  hasTriage,
  hasFeedback,
  archived,
}: EmptyStateFilters): string {
  if (search) {
    return "Try a different title"
  }
  if (tags.length > 0) {
    return "Clear a tag or choose a different combination"
  }
  if (hasTriage !== "any") {
    return "Switch the triage filter back to Any"
  }
  if (hasFeedback !== "any") {
    return "Switch the feedback filter back to Any"
  }
  return archived
    ? "Archive a conversation to hide it from the active list"
    : "Add a transcript to get started with triage"
}

export const Route = createFileRoute("/_layout/conversations")({
  component: Conversations,
  head: () => ({
    meta: [
      {
        title: "Conversations - FastAPI Template",
      },
    ],
  }),
})

function ConversationsTableContent({
  userId,
  search,
  archived,
  tags,
  hasTriage,
  hasFeedback,
  page,
  onPrevious,
  onNext,
}: {
  userId: string | null
  search: string
  archived: boolean
  tags: string[]
  hasTriage: "any" | "triaged" | "untriaged"
  hasFeedback: "any" | "feedback" | "none"
  page: number
  onPrevious: () => void
  onNext: () => void
}) {
  const { data: conversations } = useSuspenseQuery({
    queryFn: async () =>
      (
        await ConversationsService.readConversations({
          query: {
            skip: page * PAGE_SIZE,
            limit: PAGE_SIZE,
            search,
            archived,
            tags,
            has_triage:
              hasTriage === "any" ? undefined : hasTriage === "triaged",
            has_feedback:
              hasFeedback === "any" ? undefined : hasFeedback === "feedback",
          },
        })
      ).data,
    queryKey: [
      "conversations",
      userId,
      { search, page, archived, tags, hasTriage, hasFeedback },
    ],
  })

  const firstRow = conversations.count === 0 ? 0 : page * PAGE_SIZE + 1
  const lastRow = Math.min((page + 1) * PAGE_SIZE, conversations.count)
  const hasPrevious = page > 0
  const hasNext = lastRow < conversations.count

  return (
    <div className="flex flex-col gap-4">
      {conversations.data.length === 0 ? (
        <div className="flex flex-col items-center justify-center text-center py-12">
          <div className="rounded-full bg-muted p-4 mb-4">
            <MessagesSquare className="h-8 w-8 text-muted-foreground" />
          </div>
          <h3 className="text-lg font-semibold">
            {emptyStateTitle({
              search,
              tags,
              hasTriage,
              hasFeedback,
              archived,
            })}
          </h3>
          <p className="text-muted-foreground">
            {emptyStateDescription({
              search,
              tags,
              hasTriage,
              hasFeedback,
              archived,
            })}
          </p>
        </div>
      ) : (
        <DataTable columns={columns} data={conversations.data} />
      )}

      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <p className="text-sm text-muted-foreground">
          {conversations.count === 0
            ? archived
              ? "No archived conversations"
              : "No conversations"
            : `Showing ${firstRow} to ${lastRow} of ${conversations.count} conversations`}
        </p>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={onPrevious}
            disabled={!hasPrevious}
          >
            <ChevronLeft className="mr-2 size-4" />
            Previous
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={onNext}
            disabled={!hasNext}
          >
            Next
            <ChevronRight className="ml-2 size-4" />
          </Button>
        </div>
      </div>
    </div>
  )
}

function ConversationsTable({
  userId,
  search,
  archived,
  tags,
  hasTriage,
  hasFeedback,
  page,
  onPrevious,
  onNext,
}: {
  userId: string | null
  search: string
  archived: boolean
  tags: string[]
  hasTriage: "any" | "triaged" | "untriaged"
  hasFeedback: "any" | "feedback" | "none"
  page: number
  onPrevious: () => void
  onNext: () => void
}) {
  return (
    <Suspense fallback={<PendingConversations />}>
      <ConversationsTableContent
        userId={userId}
        search={search}
        archived={archived}
        tags={tags}
        hasTriage={hasTriage}
        hasFeedback={hasFeedback}
        page={page}
        onPrevious={onPrevious}
        onNext={onNext}
      />
    </Suspense>
  )
}

function Conversations() {
  const { user } = useAuth()
  const userId = user?.id ?? null
  const matchRoute = useMatchRoute()
  const [search, setSearch] = useState("")
  const [page, setPage] = useState(0)
  const [archived, setArchived] = useState(false)
  const [tags, setTags] = useState<string[]>([])
  const [hasTriage, setHasTriage] = useState<"any" | "triaged" | "untriaged">(
    "any",
  )
  const [hasFeedback, setHasFeedback] = useState<"any" | "feedback" | "none">(
    "any",
  )

  // The detail route is nested under this one, so hand rendering to it when it
  // matches instead of showing the list above the detail view.
  if (matchRoute({ to: "/conversations/$id", fuzzy: false })) {
    return <Outlet />
  }

  const applySearch = (query: string) => {
    setSearch(query)
    setPage(0)
  }

  const applyArchived = (showArchived: boolean) => {
    setArchived(showArchived)
    setPage(0)
  }

  const applyTags = (names: string[]) => {
    setTags(names)
    setPage(0)
  }

  const applyHasTriage = (value: "any" | "triaged" | "untriaged") => {
    setHasTriage(value)
    setPage(0)
  }

  const applyHasFeedback = (value: "any" | "feedback" | "none") => {
    setHasFeedback(value)
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Conversations</h1>
          <p className="text-muted-foreground">
            Create conversations and triage them
          </p>
        </div>
        <div className="flex items-center gap-2">
          <ImportConversation userId={userId} />
          <AddConversation userId={userId} />
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <ConversationSearch appliedQuery={search} onSearch={applySearch} />
        <fieldset className="m-0 flex items-center gap-2 border-0 p-0">
          <legend className="sr-only">Conversation lifecycle filter</legend>{" "}
          <Button
            variant={archived ? "outline" : "default"}
            size="sm"
            aria-pressed={!archived}
            onClick={() => applyArchived(false)}
          >
            Active
          </Button>
          <Button
            variant={archived ? "default" : "outline"}
            size="sm"
            aria-pressed={archived}
            onClick={() => applyArchived(true)}
          >
            Archived
          </Button>
        </fieldset>
      </div>

      <TagFilter selected={tags} onChange={applyTags} />

      <div className="flex flex-wrap items-center gap-4">
        <fieldset className="m-0 flex items-center gap-2 border-0 p-0">
          <legend className="sr-only">Triage filter</legend>
          <Button
            variant={hasTriage === "any" ? "default" : "outline"}
            size="sm"
            aria-pressed={hasTriage === "any"}
            onClick={() => applyHasTriage("any")}
          >
            Any
          </Button>
          <Button
            variant={hasTriage === "triaged" ? "default" : "outline"}
            size="sm"
            aria-pressed={hasTriage === "triaged"}
            onClick={() => applyHasTriage("triaged")}
          >
            Triaged
          </Button>
          <Button
            variant={hasTriage === "untriaged" ? "default" : "outline"}
            size="sm"
            aria-pressed={hasTriage === "untriaged"}
            onClick={() => applyHasTriage("untriaged")}
          >
            Not triaged
          </Button>
        </fieldset>

        <fieldset className="m-0 flex items-center gap-2 border-0 p-0">
          <legend className="sr-only">Feedback filter</legend>
          <Button
            variant={hasFeedback === "any" ? "default" : "outline"}
            size="sm"
            aria-pressed={hasFeedback === "any"}
            onClick={() => applyHasFeedback("any")}
          >
            Any
          </Button>
          <Button
            variant={hasFeedback === "feedback" ? "default" : "outline"}
            size="sm"
            aria-pressed={hasFeedback === "feedback"}
            onClick={() => applyHasFeedback("feedback")}
          >
            Feedback
          </Button>
          <Button
            variant={hasFeedback === "none" ? "default" : "outline"}
            size="sm"
            aria-pressed={hasFeedback === "none"}
            onClick={() => applyHasFeedback("none")}
          >
            No feedback
          </Button>
        </fieldset>
      </div>

      <ConversationsTable
        userId={userId}
        search={search}
        archived={archived}
        tags={tags}
        hasTriage={hasTriage}
        hasFeedback={hasFeedback}
        page={page}
        onPrevious={() => setPage((current) => Math.max(current - 1, 0))}
        onNext={() => setPage((current) => current + 1)}
      />
    </div>
  )
}
