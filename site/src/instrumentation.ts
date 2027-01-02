import type { Instrumentation } from "next";
import { sendCrash } from "@/lib/crash-report";

// Next.js calls this for an error in a server component or a route handler.
export const onRequestError: Instrumentation.onRequestError = async (error, _request, context) => {
  await sendCrash(
    error,
    { side: "server", path: context.routePath, release: process.env.VERCEL_GIT_COMMIT_SHA },
    process.env.NEXT_PUBLIC_SENTRY_DSN,
  );
};
