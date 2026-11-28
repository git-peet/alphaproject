import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Plus, X } from "lucide-react"
import { useState } from "react"
import type { TagPublic } from "@/client"
import { ConversationsService } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import useCustomToast from "@/hooks/useCustomToast"
import { handleError } from "@/utils"

export const TAG_NAME_MAX_LENGTH = 32
export const MAX_TAGS_PER_CONVERSATION = 8

interface ConversationTagsProps {
  id: string
  userId: string | null | undefined
  tags: TagPublic[]
}

/**
 * Adds and removes tags on one conversation.
 *
 * Each change replaces the whole tag set on the server, which normalizes names,
 * enforces the per-conversation limit, and cleans up tags this conversation was
 * the last to use.
 */
const ConversationTags = ({ id, userId, tags }: ConversationTagsProps) => {
  const queryClient = useQueryClient()
  const { showErrorToast } = useCustomToast()
  const [draft, setDraft] = useState("")

  const mutation = useMutation({
    mutationFn: (names: string[]) =>
      ConversationsService.setConversationTags({
        path: { id },
        body: { tags: names },
      }),
    onSuccess: () => {
      setDraft("")
    },
    onError: handleError.bind(showErrorToast),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["conversations", userId] })
      queryClient.invalidateQueries({
        queryKey: ["conversations", userId, id],
      })
      queryClient.invalidateQueries({ queryKey: ["tags", userId] })
    },
  })

  const names = tags.map((tag) => tag.name)
  const atLimit = names.length >= MAX_TAGS_PER_CONVERSATION

  const addTag = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const name = draft.trim()
    if (!name) {
      return
    }
    mutation.mutate([...names, name])
  }

  const removeTag = (name: string) => {
    mutation.mutate(names.filter((entry) => entry !== name))
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        {tags.length === 0 ? (
          <p className="text-sm text-muted-foreground">No tags yet</p>
        ) : (
          tags.map((tag) => (
            <Badge key={tag.id} variant="outline" className="gap-1 py-1">
              {tag.name}
              <button
                type="button"
                className="rounded-full p-0.5 hover:bg-muted"
                aria-label={`Remove tag ${tag.name}`}
                onClick={() => removeTag(tag.name)}
                disabled={mutation.isPending}
              >
                <X className="size-3" />
              </button>
            </Badge>
          ))
        )}
      </div>

      <form
        onSubmit={addTag}
        className="flex w-full max-w-md items-center gap-2"
      >
        <Input
          value={draft}
          maxLength={TAG_NAME_MAX_LENGTH}
          placeholder={
            atLimit
              ? `Limit of ${MAX_TAGS_PER_CONVERSATION} tags reached`
              : "Add a tag"
          }
          aria-label="Add a tag"
          disabled={atLimit || mutation.isPending}
          onChange={(event) => setDraft(event.target.value)}
        />
        <Button
          type="submit"
          variant="secondary"
          disabled={atLimit || mutation.isPending}
        >
          <Plus className="mr-2 size-4" />
          Add
        </Button>
      </form>
    </div>
  )
}

export default ConversationTags
