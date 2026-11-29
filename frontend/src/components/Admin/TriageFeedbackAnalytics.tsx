import { useQuery } from "@tanstack/react-query"

import { TriageFeedbackService } from "@/client"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"

interface BucketRow {
  helpful: number
  not_helpful: number
  unrated: number
  total: number
  intent?: string | null
  sentiment?: string | null
  provider?: string | null
  model?: string | null
}

type BucketField = "intent" | "sentiment" | "provider" | "model"

const Metric = ({ label, value }: { label: string; value: number }) => (
  <div className="rounded-md border p-3">
    <p className="text-xs text-muted-foreground">{label}</p>
    <p className="text-xl font-semibold">{value}</p>
  </div>
)

const BucketTable = ({
  title,
  label,
  field,
  rows,
}: {
  title: string
  label: string
  field: BucketField
  rows: BucketRow[]
}) => (
  <div className="flex flex-col gap-2">
    <p className="text-sm font-medium">{title}</p>
    {rows.length === 0 ? (
      <p className="text-sm text-muted-foreground">No data</p>
    ) : (
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{label}</TableHead>
            <TableHead className="text-right">Helpful</TableHead>
            <TableHead className="text-right">Not helpful</TableHead>
            <TableHead className="text-right">Unrated</TableHead>
            <TableHead className="text-right">Total</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={String(row[field])}>
              <TableCell className="font-mono text-xs">
                {row[field] ?? "unknown"}
              </TableCell>
              <TableCell className="text-right">{row.helpful}</TableCell>
              <TableCell className="text-right">{row.not_helpful}</TableCell>
              <TableCell className="text-right">{row.unrated}</TableCell>
              <TableCell className="text-right">{row.total}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    )}
  </div>
)

/**
 * Content-free triage feedback aggregates for administrators.
 *
 * The endpoint returns only bounded labels and counts, so this view never shows
 * a transcript, title, conversation, or user.
 */
const TriageFeedbackAnalytics = () => {
  const { data, isLoading } = useQuery({
    queryFn: async () =>
      (await TriageFeedbackService.feedbackReadTriageFeedback()).data,
    queryKey: ["triage-feedback"],
  })

  return (
    <Card>
      <CardHeader>
        <CardTitle>Triage feedback</CardTitle>
        <CardDescription>
          Aggregate helpful and not-helpful ratings across all accounts. No
          conversation content is included.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {isLoading || !data ? (
          <Skeleton className="h-40 w-full" />
        ) : (
          <div className="flex flex-col gap-4">
            <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
              <Metric label="Revisions" value={data.revisions_total} />
              <Metric label="Rated" value={data.rated_total} />
              <Metric label="Helpful" value={data.helpful_total} />
              <Metric label="Not helpful" value={data.not_helpful_total} />
              <Metric label="Unrated" value={data.unrated_total} />
              <Metric
                label="Unrated current"
                value={data.unrated_current_total}
              />
            </div>
            <div className="grid gap-6 md:grid-cols-2">
              <BucketTable
                title="By intent"
                label="Intent"
                field="intent"
                rows={data.by_intent}
              />
              <BucketTable
                title="By sentiment"
                label="Sentiment"
                field="sentiment"
                rows={data.by_sentiment}
              />
              <BucketTable
                title="By provider"
                label="Provider"
                field="provider"
                rows={data.by_provider}
              />
              <BucketTable
                title="By model"
                label="Model"
                field="model"
                rows={data.by_model}
              />
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export default TriageFeedbackAnalytics
