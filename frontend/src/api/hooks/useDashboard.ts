import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import type { ApiResponse } from "@/types/api";
import type { ProjectExportApiPayload, ProjectExportPayload } from "@/types/exporter";
import { compactExportToProjectExportPayload } from "@/utils/exporter/exportCompact";

export { useProject } from "./project/project";

/** `enabled` lets a caller hold the request back until the project is known to
 * be importable — an export POST against an unimported project has no data to
 * read and would only fault the backend's export engine. */
export function useProjectExport(
  projectId: string,
  { enabled = true }: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: queryKeys.projects.export(projectId),
    queryFn: async (): Promise<ProjectExportPayload> => {
      const response = await api.post<ApiResponse<ProjectExportApiPayload>>(
        `/api/projects/${projectId}/export/`,
        { payload_format: "compact" },
      );
      return compactExportToProjectExportPayload(response.data);
    },
    enabled: !!projectId && enabled,
    refetchOnWindowFocus: false,
    staleTime: 0,
  });
}

interface ExportChecklistResponse {
  checked_item_keys: string[];
}

export function useSetExportChecklistItem(projectId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async ({ itemKey, checked }: { itemKey: string; checked: boolean }) => {
      const response = await api.patch<ApiResponse<ExportChecklistResponse>>(
        `/api/projects/${projectId}/export/checklist`,
        { item_key: itemKey, checked },
      );
      return response.data;
    },
    onMutate: async ({ itemKey, checked }) => {
      const queryKey = queryKeys.projects.export(projectId);
      await queryClient.cancelQueries({ queryKey });
      const previous = queryClient.getQueryData<ProjectExportPayload>(queryKey);
      queryClient.setQueryData<ProjectExportPayload>(queryKey, (current) => {
        if (!current) return current;
        const checkedItemKeys = new Set(current.checked_item_keys ?? []);
        if (checked) checkedItemKeys.add(itemKey);
        else checkedItemKeys.delete(itemKey);
        return { ...current, checked_item_keys: [...checkedItemKeys] };
      });
      return { previous };
    },
    onError: (_error, _variables, context) => {
      if (context?.previous) {
        queryClient.setQueryData(queryKeys.projects.export(projectId), context.previous);
      }
    },
    onSuccess: (data) => {
      queryClient.setQueryData<ProjectExportPayload>(
        queryKeys.projects.export(projectId),
        (current) =>
          current ? { ...current, checked_item_keys: data.checked_item_keys } : current,
      );
    },
  });
}

export function useClearExportChecklist(projectId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async () => {
      const response = await api.delete<ApiResponse<ExportChecklistResponse>>(
        `/api/projects/${projectId}/export/checklist`,
      );
      return response.data;
    },
    onMutate: async () => {
      const queryKey = queryKeys.projects.export(projectId);
      await queryClient.cancelQueries({ queryKey });
      const previous = queryClient.getQueryData<ProjectExportPayload>(queryKey);
      queryClient.setQueryData<ProjectExportPayload>(queryKey, (current) =>
        current ? { ...current, checked_item_keys: [] } : current,
      );
      return { previous };
    },
    onError: (_error, _variables, context) => {
      if (context?.previous) {
        queryClient.setQueryData(queryKeys.projects.export(projectId), context.previous);
      }
    },
    onSuccess: (data) => {
      queryClient.setQueryData<ProjectExportPayload>(
        queryKeys.projects.export(projectId),
        (current) =>
          current ? { ...current, checked_item_keys: data.checked_item_keys } : current,
      );
    },
  });
}
