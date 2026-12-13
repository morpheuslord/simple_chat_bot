import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AdminApi } from "../api/admin";
import { ApiClient, ApiError } from "../api/client";
import type { Admin, Area, Bot, Level, Page, SessionResponse } from "../api/types";
import { Access } from "../lib/access";

export type SessionEvent = "ended" | "forbidden";

/** Lets the API client tell the auth layer that the session ended or that access was refused. */
export class SessionSignal {
  private listener: ((event: SessionEvent, error?: ApiError) => void) | null = null;
  readonly fire = (event: SessionEvent = "ended", error?: ApiError) => this.listener?.(event, error);
  listen(fn: ((event: SessionEvent, error?: ApiError) => void) | null) {
    this.listener = fn;
  }
}

export function createServices() {
  const signal = new SessionSignal();
  const client = new ApiClient({ onUnauthorized: () => signal.fire("ended"), onForbidden: (e) => signal.fire("forbidden", e) });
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
  /** The signed-in user's role and effective access (no access when signed out). */
  access: Access;
  /** The one permission check the whole app uses. */
  can: (area: Area, level?: Level) => boolean;
  insecure: boolean;
  loading: boolean;
  /** Single-use two-factor recovery codes the signed-in user has left (0 when none were made). */
  recoveryCodesLeft: number;
  /** True after the server ended a session that was in use (expired, revoked elsewhere): the sign-in page says so. */
  sessionEnded: boolean;
  /** Set when a refused call showed that this account's access changed mid-session. */
  notice: string | null;
  dismissNotice: () => void;
  setSession: (s: SessionResponse) => void;
  /** Reads /auth/me again; signs out when the session has ended. `reason` leads the notice if access changed. */
  refresh: (reason?: string) => Promise<void>;
  signOut: () => Promise<void>;
  /** Drops the local session without asking the server, for when the server already ended it on purpose. */
  forget: () => void;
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

  const [notice, setNotice] = useState<string | null>(null);
  const [sessionEnded, setSessionEnded] = useState(false);

  const current = useRef(session);
  useEffect(() => {
    current.current = session;
  }, [session]);

  /** `ended`: the server ended a session that was in use, so the sign-in page explains why it is back. */
  const clear = useCallback((ended = false) => {
    setSessionEnded(ended && current.current !== null);
    setSessionState(null);
    setNotice(null);
    queryClient.clear();
  }, [queryClient]);

  // One /auth/me at a time, however many calls were refused together.
  const refreshing = useRef<Promise<void> | null>(null);
  const refresh = useCallback((reason?: string) => {
    refreshing.current ??= services.api
      .me()
      .then((s) => {
        const before = current.current;
        if (before && !Access.of(before.admin).equals(Access.of(s.admin))) {
          setNotice([reason, "Your access changed while you were signed in. The menu and pages now show what you can use."].filter(Boolean).join(" "));
          void queryClient.invalidateQueries();
        }
        setSessionState(s);
      })
      .catch((e: unknown) => {
        if (e instanceof ApiError && e.status === 401) clear(true);
      })
      .finally(() => {
        refreshing.current = null;
      });
    return refreshing.current;
  }, [services, queryClient, clear]);

  useEffect(() => {
    services.signal.listen((event, error) => (event === "ended" ? clear(true) : void refresh(error?.message)));
    return () => services.signal.listen(null);
  }, [services, clear, refresh]);

  const value = useMemo<AuthState>(() => {
    const access = Access.of(session?.admin);
    return {
      admin: session?.admin ?? null,
      access,
      can: (area, level = "view") => access.can(area, level),
      insecure,
      loading: !checked && !session,
      recoveryCodesLeft: session?.recovery_codes_left ?? 0,
      sessionEnded,
      notice,
      dismissNotice: () => setNotice(null),
      setSession: (s) => {
        setSessionState(s);
        setNotice(null);
        setSessionEnded(false);
        if (s.insecure_transport !== undefined) setInsecure(s.insecure_transport);
        queryClient.clear();
      },
      refresh,
      signOut: async () => {
        try {
          await services.api.logout();
        } catch (e) {
          if (!(e instanceof ApiError)) throw e;
        }
        services.api.client.setCsrfToken(null);
        clear();
      },
      forget: () => {
        services.api.client.setCsrfToken(null);
        clear();
      },
    };
  }, [session, insecure, checked, notice, sessionEnded, queryClient, services, clear, refresh]);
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
  const { can } = useAuth();
  // Pickers on other pages use this list; without bots access there is nothing to ask for.
  const enabled = can("bots", "view");
  const q = useQuery({ queryKey: ["bots"], queryFn: () => api.bots(), enabled });
  return { bots: q.data?.items ?? [], isPending: enabled && q.isPending, error: q.error };
}
