import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Archive, ArchiveRestore } from "lucide-react"

import { ConversationsService } from "@/client"
import { LoadingButton } from "@/components/ui/loading-button"
import useCustomToast from "@/hooks/useCustomToast"
import { handleError } from "@/utils"

interface ArchiveConversationProps {
  id: string
  userId: string | null | undefined
  archived: boolean
  onArchived: () => void
}

/**
 * Archives or restores one conversation.
 *
 * Archiving is a lifecycle change rather than a deletion, so the transcript and
 * any stored triage result stay intact and the conversation can be restored.
 */
const ArchiveConversation = ({
  id,
  userId,
  archived,
  onArchived,
}: ArchiveConversationProps) => {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const mutation = useMutation({
    mutationFn: () =>
      archived
        ? ConversationsService.restoreConversation({ path: { id } })
        : ConversationsService.archiveConversation({ path: { id } }),
    onSuccess: () => {
      showSuccessToast(
        archived ? "Conversation restored" : "Conversation archived",
      )
      if (!archived) {
        onArchived()
      }
    },
    onError: handleError.bind(showErrorToast),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["conversations", userId] })
      queryClient.invalidateQueries({
        queryKey: ["conversations", userId, id],
      })
    },
  })

  return (
    <LoadingButton
      variant="outline"
      loading={mutation.isPending}
      onClick={() => mutation.mutate()}
    >
      {archived ? (
        <ArchiveRestore className="mr-2 size-4" />
      ) : (
        <Archive className="mr-2 size-4" />
      )}
      {archived ? "Restore" : "Archive"}
    </LoadingButton>
  )
}

export default ArchiveConversation
