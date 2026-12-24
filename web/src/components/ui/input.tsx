import * as React from "react"
import { textDirection } from "@/lib/text-direction"
import { cn } from "@/lib/utils"

/**
 * A text field in the mockup's style: a hairline outline on the page
 * background, 8px radius. Disabled (on its own or in a disabled fieldset),
 * it looks locked like a disabled button: muted, readable, not-allowed cursor.
 * Hebrew in it reads right to left.
 */
function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      dir={type !== "password" && typeof props.value === "string" ? textDirection(props.value) : undefined}
      className={cn(
        "h-[34px] w-full min-w-0 rounded-lg border border-border bg-background px-3 py-1 text-sm text-foreground transition-[color,box-shadow] outline-none selection:bg-primary selection:text-primary-foreground placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:border-border-subtle disabled:bg-muted disabled:text-muted-foreground",
        "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
        "aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40",
        className
      )}
      {...props}
    />
  )
}

export { Input }
