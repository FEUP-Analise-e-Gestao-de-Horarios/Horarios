import { useEffect, useRef } from "react";
import { SCHEDULE_DIALOG_DATA_ATTR } from "./dismissable";

/** Which weeks a change to a recurring class applies to. */
export type WeekScope = "selected" | "block";

interface WeekScopeDialogProps {
  open: boolean;
  /** Why the question is being asked, e.g. which class repeats beyond the selection. */
  message: string;
  /** Week range of the selection the class falls in, e.g. "3-4". */
  selectedRange?: string;
  /** Week range of every week the class repeats in, e.g. "1-10". */
  blockRange?: string;
  onChoose: (scope: WeekScope) => void;
  onCancel: () => void;
}

/**
 * Asked before saving a change to a class that repeats in more weeks than the
 * ones currently selected: apply it only to the selected weeks, or to every
 * week the class runs.
 */
export default function WeekScopeDialog({
  open,
  message,
  selectedRange,
  blockRange,
  onChoose,
  onCancel,
}: WeekScopeDialogProps) {
  const selectedButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    selectedButtonRef.current?.focus();
    // Capture phase, and stop it there: Escape cancels this question only,
    // rather than also dismissing the edit drawer listening underneath.
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      onCancel();
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [open, onCancel]);

  if (!open) return null;

  const optionClass =
    "w-full rounded border-none px-4 py-2.5 text-left text-sm text-white cursor-pointer transition-colors";

  return (
    <div
      {...{ [SCHEDULE_DIALOG_DATA_ATTR]: "" }}
      className="fixed inset-0 z-[100] flex items-center justify-center"
    >
      <button
        type="button"
        onClick={onCancel}
        className="absolute inset-0 bg-black/40 border-none cursor-default"
        aria-label="Cancelar"
        tabIndex={-1}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="week-scope-title"
        className="relative bg-white rounded-lg p-6 w-[440px] max-w-[92vw] flex flex-col gap-4 shadow-[rgba(0,0,0,0.1)_0_10px_15px_-3px,rgba(0,0,0,0.05)_0_4px_6px_-2px]"
      >
        <h2 id="week-scope-title" className="m-0 text-[#08060d] text-lg">
          Aplicar a que semanas?
        </h2>
        <p className="m-0 text-sm text-[#6b6375]">{message}</p>
        <div className="flex flex-col gap-2">
          <button
            ref={selectedButtonRef}
            type="button"
            onClick={() => onChoose("selected")}
            className={`${optionClass} bg-[#8c2d19] font-semibold hover:bg-[#722415]`}
          >
            Só nas semanas selecionadas
            {selectedRange && <span className="font-normal opacity-80"> ({selectedRange})</span>}
          </button>
          <button
            type="button"
            onClick={() => onChoose("block")}
            className={`${optionClass} bg-[#6b7280] hover:bg-[#555b66]`}
          >
            Em todas as semanas da aula
            {blockRange && <span className="opacity-80"> ({blockRange})</span>}
          </button>
        </div>
        <div className="flex justify-end">
          <button
            type="button"
            onClick={onCancel}
            className="px-4 py-2 rounded border border-[#e5e4e7] bg-white text-sm text-[#6b6375] cursor-pointer hover:text-[#08060d] transition-colors"
          >
            Cancelar
          </button>
        </div>
      </div>
    </div>
  );
}
