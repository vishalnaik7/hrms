import clsx from "clsx";
import { Camera, Trash2 } from "lucide-react";
import { useRef } from "react";

import { errorMessage } from "@/features/admin/components";
import { toast } from "@/components/feedback";
import { usePhotoActions, usePhotoUrl } from "@/features/hr/hooks";
import type { Employee } from "@/types/api";
import { initials } from "@/utils/format";

const ACCEPT = "image/png,image/jpeg,image/webp";

/** Profile photo with initials fallback; editable when ``editable`` is set. */
export function EmployeePhoto({ employee, size = "lg", editable = false }: { employee: Employee; size?: "sm" | "lg"; editable?: boolean }) {
  const url = usePhotoUrl(employee.id, employee.has_photo, employee.updated_at);
  const { upload, remove } = usePhotoActions();
  const input = useRef<HTMLInputElement>(null);
  const dims = size === "lg" ? "size-16 text-xl" : "size-9 text-sm";

  const onFile = async (file?: File) => {
    if (!file) return;
    if (!ACCEPT.split(",").includes(file.type)) return toast("Choose a PNG, JPEG or WebP image.", "error");
    if (file.size > 2 * 1024 * 1024) return toast("The photo must be at most 2 MB.", "error");
    try {
      await upload.mutateAsync({ id: employee.id, file });
      toast("Photo updated.");
    } catch (e) {
      toast(errorMessage(e, "The photo could not be uploaded"), "error");
    } finally {
      if (input.current) input.current.value = "";
    }
  };

  return (
    <div className="relative shrink-0">
      {url ? (
        <img src={url} alt={`Photo of ${employee.full_name}`} className={clsx("rounded-full object-cover ring-2 ring-white", dims)} />
      ) : (
        <div className={clsx("grid place-items-center rounded-full bg-brand-100 font-semibold text-brand-800", dims)} aria-hidden="true">
          {initials(employee.full_name)}
        </div>
      )}
      {editable && (
        <div className="absolute -right-1 -bottom-1 flex gap-1">
          <button
            type="button"
            onClick={() => input.current?.click()}
            disabled={upload.isPending}
            className="grid size-7 place-items-center rounded-full bg-white text-slate-700 shadow ring-1 ring-slate-200 hover:text-brand-700"
            aria-label={employee.has_photo ? "Change photo" : "Add photo"}
          >
            <Camera className="size-3.5" aria-hidden="true" />
          </button>
          {employee.has_photo && (
            <button
              type="button"
              onClick={async () => {
                try {
                  await remove.mutateAsync(employee.id);
                  toast("Photo removed.");
                } catch (e) {
                  toast(errorMessage(e, "The photo could not be removed"), "error");
                }
              }}
              className="grid size-7 place-items-center rounded-full bg-white text-slate-700 shadow ring-1 ring-slate-200 hover:text-danger"
              aria-label="Remove photo"
            >
              <Trash2 className="size-3.5" aria-hidden="true" />
            </button>
          )}
          <input ref={input} type="file" accept={ACCEPT} className="sr-only" aria-label="Photo file" onChange={(e) => void onFile(e.target.files?.[0])} />
        </div>
      )}
    </div>
  );
}
