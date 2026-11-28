import { useQuery } from "@tanstack/react-query"

import { ConversationsService, type TriageSentiment } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Skeleton } from "@/components/ui/skeleton"

interface TriageHistoryProps {
  conversationId: string
  userId: string | null | undefined
}

function sentimentVariant(
  sentiment: TriageSentiment,
): "default" | "secondary" | "destructive" {
  if (sentiment === "negative") {
    return "destructive"
  }
  if (sentiment === "positive") {
    return "default"
  }
  return "secondary"
}

/**
 * Lists the conversation's append-only triage revisions, newest first.
 *
 * Each row is metadata only: the result fields, when it was produced, whether
 * it is current, and the rating that belongs to that revision.
 */
const TriageHistory = ({ conversationId, userId }: TriageHistoryProps) => {
  const { data, isLoading } = useQuery({
    queryFn: async () =>
      (
        await ConversationsService.readTriageHistory({
          path: { id: conversationId },
        })
      ).data,
    queryKey: ["triageHistory", userId, conversationId],
  })

  if (isLoading) {
    return <Skeleton className="h-16 w-full" />
  }

  const revisions = data?.data ?? []
  if (revisions.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">No triage history yet</p>
    )
  }

  return (
    <ol className="flex flex-col gap-2">
      {revisions.map((revision) => (
        <li
          key={revision.revision_number}
          className="flex flex-wrap items-center gap-2 rounded-md border p-2 text-sm"
        >
          <span className="font-medium">
            Revision {revision.revision_number}
          </span>
          {revision.is_current ? <Badge>Current</Badge> : null}
          <span className="text-muted-foreground">
            {new Date(revision.triaged_at).toLocaleString()}
          </span>
          <Badge variant="outline">{revision.intent}</Badge>
          <Badge variant={sentimentVariant(revision.sentiment)}>
            {revision.sentiment}
          </Badge>
          {revision.feedback ? (
            <Badge variant="secondary">
              {revision.feedback === "helpful" ? "Helpful" : "Not helpful"}
            </Badge>
          ) : null}
        </li>
      ))}
    </ol>
  )
}

export default TriageHistory
