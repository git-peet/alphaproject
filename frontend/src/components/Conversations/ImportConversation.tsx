import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Upload } from "lucide-react"
import { useRef } from "react"
import type { conversationsImportConversationResponses } from "@/client"
import { client } from "@/client/client.gen"

import { LoadingButton } from "@/components/ui/loading-button"
import useCustomToast from "@/hooks/useCustomToast"
import { handleError } from "@/utils"

// Mirrors MAX_IMPORT_BYTES in backend/app/conversation_import.py.
export const MAX_IMPORT_BYTES = 64 * 1024

interface ImportConversationProps {
  userId: string | null | undefined
}

/**
 * Imports one conversation from a JSON file produced by Export.
 *
 * The endpoint takes the exported document as its raw request body, so no
 * generated service method exists for it. The call goes through the shared
 * configured client and passes the same security descriptor the generated
 * services use, which is what attaches the bearer token.
 */
const ImportConversation = ({ userId }: ImportConversationProps) => {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const inputRef = useRef<HTMLInputElement>(null)

  const mutation = useMutation({
    mutationFn: async (document: unknown) => {
      const { data } = await client.post<
        conversationsImportConversationResponses,
        unknown,
        true
      >({
        url: "/api/v1/conversations/import",
        body: document,
        responseType: "json",
        security: [{ scheme: "bearer", type: "http" }],
      })
      return data
    },
    onSuccess: (result) => {
      showSuccessToast(
        result.status === "exists"
          ? "Conversation already imported"
          : "Conversation imported",
      )
    },
    onError: handleError.bind(showErrorToast),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["conversations", userId] })
      queryClient.invalidateQueries({ queryKey: ["tags", userId] })
    },
  })

  const onFileSelected = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    // Allow picking the same file again after a rejection.
    event.target.value = ""
    if (!file) {
      return
    }
    if (file.size > MAX_IMPORT_BYTES) {
      showErrorToast("This import document is too large")
      return
    }
    let document: unknown
    try {
      document = JSON.parse(await file.text())
    } catch {
      showErrorToast("Invalid import document")
      return
    }
    mutation.mutate(document)
  }

  return (
    <>
      <LoadingButton
        variant="outline"
        loading={mutation.isPending}
        onClick={() => inputRef.current?.click()}
      >
        <Upload className="mr-2 size-4" />
        Import
      </LoadingButton>
      <input
        ref={inputRef}
        type="file"
        accept="application/json,.json"
        aria-label="Import conversation file"
        className="hidden"
        onChange={onFileSelected}
      />
    </>
  )
}

export default ImportConversation
