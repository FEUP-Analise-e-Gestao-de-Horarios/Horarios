import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import { FLAGS } from "@/config/featureFlags";
import type { ApiResponse } from "@/types/api";
import type { SessionPatch, SessionResponse } from "@/types/project/sessions";

/**
 * Every session save of a project shares this scope, so TanStack Query runs
 * them one at a time in the order they were sent. Without it an undo clicked
 * right after a change could reach the server before the change it undoes,
 * leaving the change in place.
 */
export function sessionMutationScope(projectId: string): { id: string } {
  return { id: `project-sessions-${projectId}` };
}

/**
 * Move/edit a session. While `FLAGS.sessionMutations` is off the
 * mutation resolves with null and persists nothing — unsaved changes live in
 * the local-edit layer (`useLocalSessionEdits`) instead, so callers share one
 * code path before and after the endpoint ships.
 */
export function useUpdateSession(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    scope: sessionMutationScope(projectId),
    mutationFn: async ({
      sessionId,
      patch,
    }: {
      sessionId: string;
      patch: SessionPatch;
    }): Promise<SessionResponse | null> => {
      if (!FLAGS.sessionMutations) return null;
      const res = await api.patch<ApiResponse<SessionResponse>>(
        `/api/projects/${projectId}/sessions/${sessionId}`,
        patch,
      );
      return res.data;
    },
    onSuccess: (updated) => {
      if (!updated) return;
      void queryClient.invalidateQueries({
        queryKey: queryKeys.projects.sessionsRoot(projectId),
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.projects.conflictsRoot(projectId),
      });
    },
  });
}
