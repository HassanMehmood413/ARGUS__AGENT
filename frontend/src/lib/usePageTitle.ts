import { useEffect } from "react";

const SITE = "Argus Agent";

/**
 * The browser tab names the page: "The graveyard · Argus Agent". The landing
 * page's own title comes back when the page goes away.
 */
export function usePageTitle(title: string): void {
  useEffect(() => {
    const previous = document.title;
    document.title = `${title} · ${SITE}`;
    return () => {
      document.title = previous;
    };
  }, [title]);
}
