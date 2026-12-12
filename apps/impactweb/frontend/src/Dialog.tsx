import { useLayoutEffect, useRef, type ReactNode } from "react";

type Props = {
  label: string;
  className: "drawer-backdrop" | "modal-backdrop";
  onClose: () => void;
  children: ReactNode;
};

export function Dialog({ label, className, onClose, children }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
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
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      {children}
    </dialog>
  );
}
