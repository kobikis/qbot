import * as React from "react"
import { textDirection } from "@/lib/text-direction"
import { cn } from "@/lib/utils"

/** A multi-line text field, styled as Input. Hebrew in it reads right to left. */
function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  return (
    <textarea
      data-slot="textarea"
      dir={typeof props.value === "string" ? textDirection(props.value) : undefined}
      className={cn(
        "min-h-16 w-full min-w-0 rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground transition-[color,box-shadow] outline-none selection:bg-primary selection:text-primary-foreground placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:border-border-subtle disabled:bg-muted disabled:text-muted-foreground",
        "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
        className
      )}
      {...props}
    />
  )
}

export { Textarea }
