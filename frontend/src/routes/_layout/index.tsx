import { useQuery } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"

import { DashboardService, type DashboardSummary } from "@/client"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
} from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import useAuth from "@/hooks/useAuth"

export const Route = createFileRoute("/_layout/")({
  component: Dashboard,
  head: () => ({
    meta: [
      {
        title: "Dashboard - FastAPI Template",
      },
    ],
  }),
})

const METRICS: { key: keyof DashboardSummary; label: string }[] = [
  { key: "items_total", label: "Items" },
  { key: "conversations_total", label: "Conversations" },
  { key: "conversations_active", label: "Active conversations" },
  { key: "conversations_archived", label: "Archived conversations" },
  { key: "tags_total", label: "Tags" },
  { key: "triage_revisions_total", label: "Triage revisions" },
  { key: "feedback_given_total", label: "Feedback given" },
]

/**
 * Count cards for the signed-in user's own activity.
 *
 * The endpoint returns integers only, so nothing here can render conversation
 * content, an email, or another account's data.
 */
function DashboardSummaryCards() {
  const { user } = useAuth()
  const userId = user?.id ?? null
  const { data, isPending, isError, refetch, isFetching } = useQuery({
    queryFn: async () => (await DashboardService.readDashboardSummary()).data,
    queryKey: ["dashboard-summary", userId],
    // A failed dashboard should show the error state immediately rather than
    // retry in the background; the user drives the retry.
    retry: false,
  })

  if (isPending) {
    return (
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {METRICS.map((metric) => (
          <Skeleton key={metric.key} className="h-24 w-full" />
        ))}
      </div>
    )
  }

  if (isError || !data) {
    return (
      <Card>
        <CardHeader>
          <CardDescription>Could not load your dashboard</CardDescription>
        </CardHeader>
        <CardContent>
          <Button
            variant="outline"
            onClick={() => refetch()}
            disabled={isFetching}
          >
            Retry
          </Button>
        </CardContent>
      </Card>
    )
  }

  const isEmpty = METRICS.every((metric) => data[metric.key] === 0)

  return (
    <div className="flex flex-col gap-4">
      {isEmpty ? (
        <p className="text-muted-foreground">
          Nothing here yet. Create an item or a conversation and your activity
          will show up here.
        </p>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {METRICS.map((metric) => (
          <Card key={metric.key}>
            <CardHeader>
              <CardDescription>{metric.label}</CardDescription>
            </CardHeader>
            <CardContent>
              <p className="text-3xl font-semibold">{data[metric.key]}</p>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  )
}

function Dashboard() {
  const { user: currentUser } = useAuth()

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl truncate max-w-sm">
          Hi, {currentUser?.full_name || currentUser?.email} 👋
        </h1>
        <p className="text-muted-foreground">
          Welcome back, nice to see you again!!!
        </p>
      </div>
      <DashboardSummaryCards />
    </div>
  )
}
