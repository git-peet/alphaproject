import { useMutation } from "@tanstack/react-query"
import { Download } from "lucide-react"

import { UsersService } from "@/client"
import { LoadingButton } from "@/components/ui/loading-button"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { handleError } from "@/utils"

/**
 * Downloads the caller's complete account bundle.
 *
 * The API authenticates with a bearer token, so a plain anchor would send no
 * credentials. The bundle is fetched through the generated client and saved from
 * a short-lived Blob URL instead.
 */
const ExportAccountData = () => {
  const { user } = useAuth()
  const { showSuccessToast, showErrorToast } = useCustomToast()

  const mutation = useMutation({
    mutationFn: async () => {
      const { data } = await UsersService.exportAccountData()
      const blob = new Blob([JSON.stringify(data, null, 2)], {
        type: "application/json",
      })
      const url = URL.createObjectURL(blob)
      try {
        const link = document.createElement("a")
        link.href = url
        link.download = `account-export-${user?.id ?? "me"}.json`
        document.body.append(link)
        link.click()
        link.remove()
      } finally {
        URL.revokeObjectURL(url)
      }
    },
    onSuccess: () => {
      showSuccessToast("Account data exported")
    },
    onError: handleError.bind(showErrorToast),
  })

  return (
    <div className="flex flex-col gap-2 rounded-md border p-4">
      <p className="text-sm font-medium">Export account data</p>
      <p className="text-sm text-muted-foreground">
        Download one JSON bundle with your profile, items, tags, conversations,
        triage results, and triage history. Passwords and other accounts' data
        are never included.
      </p>
      <LoadingButton
        variant="outline"
        className="w-fit"
        loading={mutation.isPending}
        onClick={() => mutation.mutate()}
      >
        <Download className="mr-2 size-4" />
        Export my data
      </LoadingButton>
    </div>
  )
}

export default ExportAccountData
