export const CONNECT_PATH = "/#connect";
export const JUDGE_GUIDE_URL =
  "https://github.com/devtayyabsajjad/Argus-Agent/blob/main/examples/memos/README.md#judge-test-build";

export function isPublicSite(): boolean {
  return import.meta.env.VITE_ARGUS_PUBLIC_SITE === "1";
}
