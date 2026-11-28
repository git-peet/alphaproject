import { useQuery } from "@tanstack/react-query"

import { TagsService } from "@/client"
import { Button } from "@/components/ui/button"
import useAuth from "@/hooks/useAuth"

interface TagFilterProps {
  selected: string[]
  onChange: (names: string[]) => void
}

/**
 * Filters the conversation list by the caller's own tags.
 *
 * Selecting more than one tag narrows the list to conversations carrying every
 * selected tag, matching the backend's `tags` query parameter.
 */
const TagFilter = ({ selected, onChange }: TagFilterProps) => {
  const { user } = useAuth()
  const userId = user?.id ?? null
  const { data } = useQuery({
    queryFn: async () => (await TagsService.readTags()).data,
    queryKey: ["tags", userId],
  })

  const tags = data?.data ?? []
  if (tags.length === 0) {
    return null
  }

  const toggle = (name: string) => {
    onChange(
      selected.includes(name)
        ? selected.filter((entry) => entry !== name)
        : [...selected, name],
    )
  }

  return (
    <fieldset className="m-0 flex flex-wrap items-center gap-2 border-0 p-0">
      <legend className="sr-only">Filter conversations by tag</legend>
      <Button
        variant={selected.length === 0 ? "default" : "outline"}
        size="sm"
        aria-pressed={selected.length === 0}
        onClick={() => onChange([])}
      >
        All tags
      </Button>
      {tags.map((tag) => {
        const active = selected.includes(tag.name)
        return (
          <Button
            key={tag.id}
            variant={active ? "default" : "outline"}
            size="sm"
            aria-pressed={active}
            aria-label={`Filter by tag ${tag.name}`}
            onClick={() => toggle(tag.name)}
          >
            {tag.name}
            <span className="ml-1 text-xs opacity-70">
              {tag.conversation_count}
            </span>
          </Button>
        )
      })}
    </fieldset>
  )
}

export default TagFilter
