import { useQuery } from "@tanstack/react-query"
import { useState } from "react"
import type { AuditAction, AuditOutcome } from "@/client"
import { AuditEventsService } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"

const PAGE_SIZE = 25

const ACTIONS: AuditAction[] = [
  "conversation.create",
  "conversation.update",
  "conversation.delete",
  "conversation.archive",
  "conversation.restore",
  "conversation.export",
  "conversation.import",
  "triage.run",
  "triage.feedback.set",
  "triage.feedback.clear",
]

/**
 * Content-free consequential-action audit view for administrators.
 *
 * Rows carry only a timestamp, actor, action, target, outcome, and reason code,
 * so nothing here can show a transcript, title, or model output.
 */
const AuditLog = () => {
  const [action, setAction] = useState("")
  const [outcome, setOutcome] = useState("")
  const [since, setSince] = useState("")
  const [until, setUntil] = useState("")
  const [page, setPage] = useState(0)

  const { data, isLoading } = useQuery({
    queryFn: async () =>
      (
        await AuditEventsService.eventsReadAuditEvents({
          query: {
            skip: page * PAGE_SIZE,
            limit: PAGE_SIZE,
            action: (action || undefined) as AuditAction | undefined,
            outcome: (outcome || undefined) as AuditOutcome | undefined,
            // The endpoint reads naive timestamps as UTC; a chosen day is
            // inclusive by expanding it to a half-open [start, next day) range.
            since: since ? `${since}T00:00:00Z` : undefined,
            until: until ? `${until}T23:59:59.999999Z` : undefined,
          },
        })
      ).data,
    queryKey: ["audit-events", { action, outcome, since, until, page }],
  })

  const events = data?.data ?? []
  const count = data?.count ?? 0
  const firstRow = count === 0 ? 0 : page * PAGE_SIZE + 1
  const lastRow = Math.min((page + 1) * PAGE_SIZE, count)
  const hasPrevious = page > 0
  const hasNext = lastRow < count

  const update = (setter: (value: string) => void) => (value: string) => {
    setter(value)
    setPage(0)
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Audit log</CardTitle>
        <CardDescription>
          Metadata-only record of consequential actions. No conversation content
          is included.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">Action</span>
            <select
              className="h-9 rounded-md border bg-transparent px-2 text-sm"
              value={action}
              aria-label="Filter by action"
              onChange={(event) => update(setAction)(event.target.value)}
            >
              <option value="">All actions</option>
              {ACTIONS.map((entry) => (
                <option key={entry} value={entry}>
                  {entry}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">Outcome</span>
            <select
              className="h-9 rounded-md border bg-transparent px-2 text-sm"
              value={outcome}
              aria-label="Filter by outcome"
              onChange={(event) => update(setOutcome)(event.target.value)}
            >
              <option value="">All outcomes</option>
              <option value="succeeded">succeeded</option>
              <option value="failed">failed</option>
            </select>
          </div>
          <div className="flex w-40 flex-col gap-1">
            <span className="text-xs text-muted-foreground">Since</span>
            <Input
              type="date"
              aria-label="Filter from date"
              value={since}
              onChange={(event) => update(setSince)(event.target.value)}
            />
          </div>
          <div className="flex w-40 flex-col gap-1">
            <span className="text-xs text-muted-foreground">Until</span>
            <Input
              type="date"
              aria-label="Filter to date"
              value={until}
              onChange={(event) => update(setUntil)(event.target.value)}
            />
          </div>
        </div>

        {isLoading || !data ? (
          <Skeleton className="h-32 w-full" />
        ) : events.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No audit events match these filters
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Time</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Target</TableHead>
                <TableHead>Outcome</TableHead>
                <TableHead>Reason</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {events.map((event) => (
                <TableRow key={event.id}>
                  <TableCell className="whitespace-nowrap text-sm">
                    {new Date(event.created_at).toLocaleString()}
                  </TableCell>
                  <TableCell className="font-mono text-xs">
                    {event.action}
                  </TableCell>
                  <TableCell className="font-mono text-xs">
                    {event.target_type}
                    {event.target_id ? ` · ${event.target_id}` : ""}
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant={
                        event.outcome === "failed" ? "destructive" : "secondary"
                      }
                    >
                      {event.outcome}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-sm">
                    {event.reason_code ?? "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-sm text-muted-foreground">
            {count === 0
              ? "No audit events"
              : `Showing ${firstRow} to ${lastRow} of ${count} events`}
          </p>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={!hasPrevious}
              onClick={() => setPage((current) => Math.max(current - 1, 0))}
            >
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={!hasNext}
              onClick={() => setPage((current) => current + 1)}
            >
              Next
            </Button>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

export default AuditLog
