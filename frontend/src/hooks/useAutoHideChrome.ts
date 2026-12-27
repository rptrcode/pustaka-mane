import { useCallback, useEffect, useRef, useState } from "react";

interface UseAutoHideOptions {
  pinned: boolean;
  delayMs?: number;
}

export function useAutoHideChrome({ pinned, delayMs = 2200 }: UseAutoHideOptions) {
  const [visible, setVisible] = useState(true);
  const hoveringBarRef = useRef(false);
  const timerRef = useRef<number | null>(null);
  const pinnedRef = useRef(pinned);
  pinnedRef.current = pinned;

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const scheduleHide = useCallback(() => {
    clearTimer();
    if (pinnedRef.current || hoveringBarRef.current) return;
    timerRef.current = window.setTimeout(() => {
      if (!pinnedRef.current && !hoveringBarRef.current) {
        setVisible(false);
      }
    }, delayMs);
  }, [clearTimer, delayMs]);

  const reveal = useCallback(() => {
    setVisible(true);
    scheduleHide();
  }, [scheduleHide]);

  const toggle = useCallback(() => {
    setVisible((prev) => {
      const next = !prev;
      if (next) {
        scheduleHide();
      } else {
        clearTimer();
      }
      return next;
    });
  }, [clearTimer, scheduleHide]);

  // Keep visible while any drawer/sidebar is pinned open; schedule hide once closed
  useEffect(() => {
    if (pinned) {
      clearTimer();
      setVisible(true);
    } else {
      scheduleHide();
    }
    return clearTimer;
  }, [pinned, clearTimer, scheduleHide]);

  // Reveal on pointer movement in the viewport (throttled)
  useEffect(() => {
    let lastMove = 0;
    function handlePointerMove(e: PointerEvent) {
      if (e.pointerType !== "mouse") return;
      const now = Date.now();
      if (now - lastMove < 180) return;
      lastMove = now;
      reveal();
    }
    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    return () => window.removeEventListener("pointermove", handlePointerMove);
  }, [reveal]);

  const barHoverProps = {
    onPointerEnter: () => {
      hoveringBarRef.current = true;
      clearTimer();
      setVisible(true);
    },
    onPointerLeave: () => {
      hoveringBarRef.current = false;
      scheduleHide();
    },
  };

  return {
    chromeVisible: visible || pinned,
    reveal,
    toggle,
    barHoverProps,
  };
}
