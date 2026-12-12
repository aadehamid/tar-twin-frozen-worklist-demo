import { useLayoutEffect, useRef, type ReactNode } from "react";

type Props = {
  label: string;
  descriptionId?: string;
  className: "drawer-backdrop" | "modal-backdrop";
  onClose: () => void;
  children: ReactNode;
};

export function Dialog({ label, descriptionId, className, onClose, children }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const focusBeforeCancel = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    // Close before unmount so the browser restores focus, including inside a parent drawer.
    return () => dialog.close();
  }, []);

  return (
    <dialog
      ref={ref}
      className={className}
      aria-label={label}
      aria-describedby={descriptionId}
      onCancel={(event) => {
        if (event.cancelable) {
          event.preventDefault();
          onClose();
        } else if (document.activeElement instanceof HTMLElement) {
          focusBeforeCancel.current = document.activeElement;
        }
      }}
      onClose={(event) => {
        // A repeated Escape can close the native dialog without a cancelable event.
        // Keep the draft and let the same close handler decide whether to unmount.
        const dialog = event.currentTarget;
        if (dialog.isConnected && !dialog.open) {
          dialog.showModal();
          focusBeforeCancel.current?.focus();
          focusBeforeCancel.current = null;
          onClose();
        }
      }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      {children}
    </dialog>
  );
}
