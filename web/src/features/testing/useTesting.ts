import { useNavigate, useRouterState } from "@tanstack/react-router";
import { useState } from "react";
import { referral } from "../../lib/referral";
import { usePersistentFlag } from "../../lib/storage";

/** The map with the invitation open: a link to share. */
export const TESTING_PATH = "/testovani";

/** An iPhone cannot take the Android app. */
const IPHONE = /iPhone|iPod/.test(navigator.userAgent);

/** The invitation to test the Android app: it opens by itself once per browser, on the map (never
 * over a board or a trip one came for, nor together with DÚKfinder's welcome), and the notice
 * leads back to it until it is dismissed. */
export function useTesting() {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const navigate = useNavigate();
  const [seen, setSeen] = usePersistentFlag("obehy.testers.seen", "local");
  const [dismissed, setDismissed] = usePersistentFlag("obehy.testers.dismissed", "local");
  const [opened, setOpened] = useState(
    () => !seen && !dismissed && !IPHONE && !referral && pathname === "/",
  );
  const linked = pathname === TESTING_PATH;
  return {
    opened: opened || linked,
    inviting: !dismissed && !IPHONE,
    open: () => setOpened(true),
    close: () => {
      setOpened(false);
      setSeen(true);
      if (linked) void navigate({ to: "/", replace: true });
    },
    dismiss: () => setDismissed(true),
  };
}
