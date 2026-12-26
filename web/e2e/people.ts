export const PASSWORD = "sample-password-only";
export const OWNER = "owner@zintara.example";
export const QUALITY = "quality@zintara.example";
export const ACCOUNTS = "accounts@zintara.example";
export const OTHER_OWNER = "owner@quorvex.example";

/** Where a signed-in browser's cookies are kept during a test run. */
export const signedIn = (email: string) => `test-results/.auth/${email}.json`;
