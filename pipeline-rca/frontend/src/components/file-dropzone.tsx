"use client"

import { useRef, useState } from "react"
import { FileUp, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { ALLOWED_UPLOADS, MAX_UPLOAD_BYTES, bytes } from "@/lib/format"
import { cn } from "@/lib/utils"

export const MAX_FILES = 20

/** Drag-and-drop file picker with the same extension / size rules the API enforces. */
export function FileDropzone({ files, onChange, disabled }: { files: File[]; onChange: (f: File[]) => void; disabled?: boolean }) {
  const input = useRef<HTMLInputElement>(null)
  const [drag, setDrag] = useState(false)
  const [errors, setErrors] = useState<string[]>([])

  function add(list: FileList | null) {
    if (!list) return
    const errs: string[] = []
    const next = [...files]
    for (const f of Array.from(list)) {
      const ext = f.name.includes(".") ? f.name.slice(f.name.lastIndexOf(".")).toLowerCase() : ""
      if (!ALLOWED_UPLOADS.includes(ext)) errs.push(`${f.name}: file type ${ext || "(none)"} is not accepted`)
      else if (f.size > MAX_UPLOAD_BYTES) errs.push(`${f.name}: larger than ${bytes(MAX_UPLOAD_BYTES)}`)
      else if (f.size === 0) errs.push(`${f.name}: file is empty`)
      else if (next.some((x) => x.name === f.name && x.size === f.size)) continue
      else if (next.length >= MAX_FILES) errs.push(`At most ${MAX_FILES} files per upload`)
      else next.push(f)
    }
    setErrors(errs)
    onChange(next)
  }

  return (
    <div className="space-y-2">
      <div
        role="button" tabIndex={0} aria-disabled={disabled}
        onClick={() => !disabled && input.current?.click()}
        onKeyDown={(e) => { if ((e.key === "Enter" || e.key === " ") && !disabled) { e.preventDefault(); input.current?.click() } }}
        onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); if (!disabled) add(e.dataTransfer.files) }}
        className={cn("flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed px-4 py-6 text-center transition-colors",
          drag ? "border-primary bg-primary/5" : "hover:bg-muted/40", disabled && "pointer-events-none opacity-50")}
      >
        <FileUp className="mb-2 size-6 text-muted-foreground" />
        <p className="text-sm font-medium">Drop files here or click to browse</p>
        <p className="mt-1 text-xs text-muted-foreground">{ALLOWED_UPLOADS.join(" ")} · max {bytes(MAX_UPLOAD_BYTES)} each · up to {MAX_FILES} files</p>
        <input ref={input} type="file" multiple hidden accept={ALLOWED_UPLOADS.join(",")} onChange={(e) => { add(e.target.files); e.target.value = "" }} />
      </div>
      {errors.length > 0 && <ul className="space-y-0.5 text-xs text-destructive">{errors.map((e) => <li key={e}>{e}</li>)}</ul>}
      {files.length > 0 && (
        <ul className="divide-y rounded-md border text-sm">
          {files.map((f, i) => (
            <li key={`${f.name}-${i}`} className="flex items-center justify-between gap-2 px-3 py-1.5">
              <span className="truncate font-mono text-xs">{f.name}</span>
              <span className="flex items-center gap-2 text-xs text-muted-foreground">
                {bytes(f.size)}
                <Button type="button" variant="ghost" size="icon" className="size-6" aria-label={`Remove ${f.name}`} disabled={disabled}
                  onClick={() => onChange(files.filter((_, j) => j !== i))}><X /></Button>
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
