"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { MessageSquareText } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, fetchGuestStatus, guestLogin, login } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [guestBusy, setGuestBusy] = React.useState(false);
  const [guestEnabled, setGuestEnabled] = React.useState(false);

  React.useEffect(() => {
    let mounted = true;
    fetchGuestStatus()
      .then((s) => {
        if (mounted) setGuestEnabled(s.enabled);
      })
      .catch(() => {
        // backend unreachable; hide guest button
      });
    return () => {
      mounted = false;
    };
  }, []);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await login(email, password);
      router.replace("/dashboard");
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 429) setError("Too many attempts. Please wait a few minutes.");
        else if (err.detail) setError(String(err.detail));
        else setError("Login failed. Please try again.");
      } else {
        setError("Could not reach the server. Is the backend running?");
      }
    } finally {
      setBusy(false);
    }
  }

  async function onGuest(e: React.MouseEvent) {
    e.preventDefault();
    setError(null);
    setGuestBusy(true);
    try {
      await guestLogin();
      router.replace("/dashboard");
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail ? String(err.detail) : "Guest login failed.");
      } else {
        setError("Could not reach the server. Is the backend running?");
      }
    } finally {
      setGuestBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-muted/30 p-4">
      <Card className="w-full max-w-sm">
        <CardHeader className="items-center text-center">
          <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-md bg-primary text-primary-foreground">
            <MessageSquareText className="h-5 w-5" />
          </div>
          <CardTitle>Issue Manager</CardTitle>
          <CardDescription>Sign in to the WhatsApp issue management dashboard</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onSubmit} className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="admin@example.com"
                required
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            {error && <p className="text-sm text-red-600">{error}</p>}
            <Button type="submit" className="w-full" disabled={busy}>
              {busy ? "Signing in…" : "Sign in"}
            </Button>
          </form>
          {guestEnabled && (
            <div className="relative my-4">
              <div className="absolute inset-0 flex items-center">
                <span className="w-full border-t" />
              </div>
              <div className="relative flex justify-center text-xs uppercase">
                <span className="bg-card px-2 text-muted-foreground">or</span>
              </div>
            </div>
          )}
          {guestEnabled && (
            <Button
              type="button"
              variant="outline"
              className="w-full"
              disabled={guestBusy}
              onClick={onGuest}
            >
              {guestBusy ? "Signing in…" : "Continue as guest (view only)"}
            </Button>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
