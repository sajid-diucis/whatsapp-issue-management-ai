"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { me } from "@/lib/api";
import type { Admin } from "@/lib/types";

interface AuthState {
  admin: Admin | null;
  loading: boolean;
  refresh: () => Promise<void>;
}

const AuthContext = React.createContext<AuthState>({
  admin: null,
  loading: true,
  refresh: async () => {},
});

export function useAuth() {
  return React.useContext(AuthContext);
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [admin, setAdmin] = React.useState<Admin | null>(null);
  const [loading, setLoading] = React.useState(true);

  const refresh = React.useCallback(async () => {
    try {
      const current = await me();
      setAdmin(current);
      setLoading(false);
    } catch {
      setAdmin(null);
      setLoading(false);
      router.replace("/login");
    }
  }, [router]);

  React.useEffect(() => {
    refresh();
  }, [refresh]);

  return (
    <AuthContext.Provider value={{ admin, loading, refresh }}>{children}</AuthContext.Provider>
  );
}

export function RequireRole({ role, children }: { role: string; children: React.ReactNode }) {
  const { admin, loading } = useAuth();
  if (loading) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center text-sm text-muted-foreground">
        Loading…
      </div>
    );
  }
  if (!admin || admin.role !== role) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center text-sm text-muted-foreground">
        You do not have permission to view this page.
      </div>
    );
  }
  return <>{children}</>;
}
