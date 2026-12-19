import * as React from "react"
import { cn } from "@/lib/utils"

/** A field's label: small and muted, above its field. */
function Label({ className, ...props }: React.ComponentProps<"label">) {
  return (
    <label
      data-slot="label"
      className={cn("flex flex-col gap-1.5 text-xs font-medium text-muted-foreground", className)}
      {...props}
    />
  )
}

export { Label }
