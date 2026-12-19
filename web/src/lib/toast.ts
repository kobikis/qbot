import { toast } from "sonner";

/** A toast the shell's Sonner toaster shows. */
export interface Toast {
  readonly kind: "success" | "error" | "info";
  readonly title: string;
  readonly description?: string;
}

export function showToast({ kind, title, description }: Toast): void {
  toast[kind](title, description === undefined ? undefined : { description });
}
