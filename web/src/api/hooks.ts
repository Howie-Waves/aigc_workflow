import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Project } from "./client";

const LIVE = 2000; // 正在做的时候，几毫秒问一次进度
const moving = (status?: string) => status === "queued" || status === "running";

export const useOptions = () => useQuery({ queryKey: ["options"], queryFn: api.options, staleTime: Infinity });

/** 每个位置有哪些模型能挑。配置改了马上生效，所以每次打开页面都重新拿。 */
export const useModels = () => useQuery({ queryKey: ["models"], queryFn: api.models });

/** 干活的程序开着没有。连不上后端时 error 有值。 */
export const useHealth = () => useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 8000, retry: false });

export const useProjects = () =>
  useQuery({ queryKey: ["projects"], queryFn: () => api.projects(), refetchInterval: (q) => (q.state.data?.some((p) => moving(p.status)) ? 4000 : false) });

export const useProject = (pid: string) =>
  useQuery({ queryKey: ["project", pid], queryFn: () => api.project(pid), refetchInterval: (q) => (moving(q.state.data?.status) ? LIVE : false) });

/** 改动一个项目。后端每次都会还回最新的样子，直接换上，不用再问一遍。 */
export function useChange<A = void>(pid: string, send: (what: A) => Promise<Project>) {
  const store = useQueryClient();
  const queryKey = ["project", pid];
  // 点按钮时可能正好有一次刷新在路上。它带回来的是旧样子，又常常后到，会把新的盖掉，所以作废
  const dropStale = () => store.cancelQueries({ queryKey });
  return useMutation({
    mutationFn: send,
    onMutate: dropStale,
    onSuccess: async (now) => {
      await dropStale();
      store.setQueryData(queryKey, now);
    },
    onError: () => store.invalidateQueries({ queryKey }), // 没改成，多半是页面旧了，重新拿一次
    onSettled: () => store.invalidateQueries({ queryKey: ["projects"] }),
  });
}
