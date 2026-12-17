import * as Primitive from "@radix-ui/react-dialog"
import { X } from "lucide-react"
import type { ComponentProps } from "react"
import { cn } from "@/lib/utils"

export const Dialog = Primitive.Root
export const DialogTitle = Primitive.Title
export const DialogDescription = Primitive.Description

export function DialogContent({ className, children, drawer, ...props }: ComponentProps<typeof Primitive.Content> & {drawer?: boolean}) {
  return <Primitive.Portal>
    <Primitive.Overlay className="fixed inset-0 z-40 bg-black/30 backdrop-blur-[3px] fade-in" />
    <Primitive.Content aria-describedby={undefined} className={cn(
      "fixed z-50 border bg-card shadow-xl fade-in",
      !drawer && "top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[min(92vw,480px)] max-h-[90dvh] overflow-y-auto rounded-3xl p-6",
      className)} {...props}>
      {children}
      <Primitive.Close aria-label="Close" className="absolute top-4 right-4 grid size-9 place-items-center rounded-full hover:bg-muted"><X size={19} /></Primitive.Close>
    </Primitive.Content>
  </Primitive.Portal>
}
