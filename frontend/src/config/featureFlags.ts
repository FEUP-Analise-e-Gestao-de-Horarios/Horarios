/**
 * Gates for features whose backend endpoints don't exist yet. While a flag is
 * off, the corresponding hooks in `@/api/hooks/project/*` serve data from
 * `@/api/mocks/scheduleMocks`; turning it on (build-time via the VITE_* env
 * var, or by editing the default here once the endpoint ships) switches to the
 * real endpoint with no call-site changes.
 */
function envFlag(value: unknown, fallback: boolean): boolean {
  if (value === undefined) return fallback;
  return value === "true" || value === "1" || value === true;
}

export const FLAGS = {
  /** PATCH /api/projects/<pid>/sessions/<sid> — now live on the backend. */
  sessionMutations: envFlag(import.meta.env.VITE_FLAG_SESSION_MUTATIONS, true),
  /**
   * GET conflicts + conflict ignore endpoints. Built separately by a
   * colleague on another branch; leave off here until that branch merges.
   */
  conflictsApi: envFlag(import.meta.env.VITE_FLAG_CONFLICTS_API, false),
} as const;
