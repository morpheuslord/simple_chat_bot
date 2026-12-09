import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { AdminApi } from "../api/admin";
import { ApiClient, ApiError } from "../api/client";
import type { Admin, Bot, Page, SessionResponse } from "../api/types";

/** Lets the API client tell the auth layer that the session ended. */
class SessionSignal {
  private listener: (() => void) | null = null;
  readonly fire = () => this.listener?.();
  listen(fn: (() => void) | null) {
    this.listener = fn;
  }
}

export function createServices() {
  const signal = new SessionSignal();
  const client = new ApiClient({ onUnauthorized: signal.fire });
  return { api: new AdminApi(client), signal };
}
export type Services = ReturnType<typeof createServices>;

const ServicesContext = createContext<Services | null>(null);

export function useApi(): AdminApi {
  const services = useContext(ServicesContext);
  if (!services) throw new Error("ServicesProvider missing");
  return services.api;
}

export interface AuthState {
  admin: Admin | null;
  insecure: boolean;
  loading: boolean;
  setSession: (s: SessionResponse) => void;
  signOut: () => Promise<void>;
}
const AuthContext = createContext<AuthState | null>(null);
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("AuthProvider missing");
  return ctx;
}

export function AppProviders({ services, children }: { services: Services; children: ReactNode }) {
  return (
    <ServicesContext.Provider value={services}>
      <AuthProvider services={services}>{children}</AuthProvider>
    </ServicesContext.Provider>
  );
}

function AuthProvider({ services, children }: { services: Services; children: ReactNode }) {
  const queryClient = useQueryClient();
  const [session, setSessionState] = useState<SessionResponse | null>(null);
  const [insecure, setInsecure] = useState(false);
  const [checked, setChecked] = useState(false);

  // Restore the session on first load. Whatever the answer, the startup check is then over.
  useEffect(() => {
    let live = true;
    services.api
      .me()
      .then((s) => {
        if (!live) return;
        setSessionState(s);
        setInsecure(!!s.insecure_transport);
      })
      .catch(() => undefined)
      .finally(() => live && setChecked(true));
    return () => {
      live = false;
    };
  }, [services]);

  const clear = useCallback(() => {
    setSessionState(null);
    queryClient.clear();
  }, [queryClient]);

  useEffect(() => {
    services.signal.listen(clear);
    return () => services.signal.listen(null);
  }, [services, clear]);

  const value = useMemo<AuthState>(
    () => ({
      admin: session?.admin ?? null,
      insecure,
      loading: !checked && !session,
      setSession: (s) => {
        setSessionState(s);
        if (s.insecure_transport !== undefined) setInsecure(s.insecure_transport);
        queryClient.clear();
      },
      signOut: async () => {
        try {
          await services.api.logout();
        } catch (e) {
          if (!(e instanceof ApiError)) throw e;
        }
        services.api.client.setCsrfToken(null);
        clear();
      },
    }),
    [session, insecure, checked, queryClient, services, clear],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** Cursor-paged list as one flat array with a load-more handle. */
export function usePagedList<T>(key: unknown[], fetchPage: (cursor: string | undefined) => Promise<Page<T>>, enabled = true) {
  const q = useInfiniteQuery({
    queryKey: key,
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled,
  });
  return {
    items: q.data?.pages.flatMap((p) => p.items) ?? [],
    isPending: q.isPending,
    error: q.error,
    hasMore: !!q.hasNextPage,
    loadMore: () => void q.fetchNextPage(),
    loadingMore: q.isFetchingNextPage,
    refetch: () => void q.refetch(),
  };
}

export function useBots(): { bots: Bot[]; isPending: boolean; error: unknown } {
  const api = useApi();
  const q = useQuery({ queryKey: ["bots"], queryFn: () => api.bots() });
  return { bots: q.data?.items ?? [], isPending: q.isPending, error: q.error };
}
