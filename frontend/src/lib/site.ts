export const CONNECT_PATH = "/#connect";
export const CONNECT_SIGN_IN_PATH = "/sign-in?continue=connect";
export const SOURCE_REPO_URL = "https://github.com/HassanMehmood413/ARGUS__AGENT";

export function isPublicSite(): boolean {
  return import.meta.env.VITE_ARGUS_PUBLIC_SITE === "1";
}

export function hostedClerkKey(): string | undefined {
  return isPublicSite() ? import.meta.env.VITE_CLERK_PUBLISHABLE_KEY?.trim() || undefined : undefined;
}

export function isInstallerSite(): boolean {
  return isPublicSite() && !hostedClerkKey();
}
