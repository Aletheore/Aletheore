import { sendCrash, watchBrowserErrors } from "@/lib/crash-report";

const dsn = process.env.NEXT_PUBLIC_SENTRY_DSN;

if (dsn) {
  watchBrowserErrors(window, (error) =>
    void sendCrash(error, { side: "browser", path: window.location.pathname, release: process.env.NEXT_PUBLIC_RELEASE }, dsn),
  );
}
