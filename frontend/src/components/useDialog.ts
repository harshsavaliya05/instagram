import { useEffect, useRef, type RefObject } from "react";

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

export type DialogProps = {
  role: "dialog";
  "aria-modal": true;
  "aria-label"?: string;
  tabIndex: number;
  ref: RefObject<HTMLDivElement | null>;
};

/**
 * Keyboard and screen-reader behaviour for one dialog panel.
 *
 * Every dialog in this app is a plain <div>, which meant a screen reader never
 * announced it, Tab walked into the page behind it, and Escape did nothing.
 * Spread the returned props onto the panel element and all of that is handled
 * the same way everywhere.
 *
 * @param open   whether the dialog is on screen right now
 * @param onClose called for Escape (and by the caller for its own buttons)
 * @param label  short name a screen reader can announce
 */
export function useDialog(open: boolean, onClose: () => void, label?: string): DialogProps {
  const ref = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLElement | null>(null);
  // Keep the latest callback without making the effect re-run every render
  // (which would steal focus back to the first field on every keystroke).
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    if (!open) return;
    back.current = document.activeElement as HTMLElement | null;
    const focusables = () =>
      Array.from(ref.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []).filter(
        (el) => el.offsetParent !== null
      );
    (focusables()[0] ?? ref.current)?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        close.current();
        return;
      }
      if (e.key !== "Tab") return;
      const list = focusables();
      if (list.length === 0) return;
      const first = list[0];
      const last = list[list.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      // Hand focus back where it was, so the keyboard user is not dropped at
      // the top of the page after closing.
      back.current?.focus?.();
    };
  }, [open]);

  return {
    role: "dialog",
    "aria-modal": true,
    ...(label ? { "aria-label": label } : {}),
    tabIndex: -1,
    ref,
  };
}
