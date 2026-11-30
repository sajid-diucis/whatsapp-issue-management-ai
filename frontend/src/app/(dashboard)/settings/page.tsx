"use client";

import * as React from "react";
import { Check, Gauge, KeyRound, Pencil } from "lucide-react";
import { useAuth } from "@/components/auth-guard";
import { useToast } from "@/components/toast";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { changePassword, fetchSettings, fetchSlaPolicies, updateSlaPolicies } from "@/lib/api";
import { ApiError } from "@/lib/api";
import type { DashboardSettings, SlaPolicies, SlaPolicyRow } from "@/lib/types";

const URGENCY_ORDER = ["critical", "high", "medium", "low", "unknown"];

export default function SettingsPage() {
  const { push } = useToast();
  const { admin } = useAuth();
  const isSuper = admin?.role === "super_admin";
  const [settings, setSettings] = React.useState<DashboardSettings | null>(null);
  const [sla, setSla] = React.useState<SlaPolicies | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [pwOpen, setPwOpen] = React.useState(false);
  const [current, setCurrent] = React.useState("");
  const [next, setNext] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [draft, setDraft] = React.useState<SlaPolicyRow[] | null>(null);
  const [saving, setSaving] = React.useState(false);

  const load = React.useCallback(async () => {
    setError(null);
    try {
      const [s, p] = await Promise.all([fetchSettings(), fetchSlaPolicies()]);
      setSettings(s);
      setSla(p);
      setDraft(p.policies);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load settings");
    }
  }, []);

  React.useEffect(() => {
    load();
  }, [load]);

  async function submitPassword() {
    setBusy(true);
    try {
      await changePassword(current, next);
      push("success", "Password changed");
      setPwOpen(false);
      setCurrent("");
      setNext("");
    } catch (err) {
      push("error", err instanceof ApiError ? String(err.detail ?? err.message) : "Failed to change password");
    } finally {
      setBusy(false);
    }
  }

  function patchDraft(urgency: string, field: keyof SlaPolicyRow, value: number | boolean) {
    setDraft((d) => (d ? d.map((p) => (p.urgency === urgency ? { ...p, [field]: value } : p)) : d));
  }

  async function saveSla() {
    if (!draft) return;
    setSaving(true);
    try {
      const updated = await updateSlaPolicies(draft.map((p) => ({
        urgency: p.urgency,
        response_minutes: p.response_minutes,
        resolution_minutes: p.resolution_minutes,
        first_reminder_minutes: p.first_reminder_minutes,
        first_escalation_minutes: p.first_escalation_minutes,
        repeat_escalation_minutes: p.repeat_escalation_minutes,
        enabled: p.enabled,
      })));
      setSla(updated);
      setDraft(updated.policies);
      push("success", "SLA policies saved");
    } catch (err) {
      push("error", err instanceof ApiError ? String(err.detail ?? err.message) : "Failed to save SLA policies");
    } finally {
      setSaving(false);
    }
  }

  if (error && !settings) return <ErrorState message={error} onRetry={load} />;
  if (!settings || !sla || !draft) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-56" />
          <Skeleton className="h-56" />
        </div>
        <Skeleton className="h-80" />
      </div>
    );
  }

  const dirty = JSON.stringify(draft.map((p) => [p.urgency, p.response_minutes, p.resolution_minutes, p.first_reminder_minutes, p.first_escalation_minutes, p.repeat_escalation_minutes, p.enabled])) !==
    JSON.stringify(sla.policies.map((p) => [p.urgency, p.response_minutes, p.resolution_minutes, p.first_reminder_minutes, p.first_escalation_minutes, p.repeat_escalation_minutes, p.enabled]));

  return (
    <div>
      <PageHeader
        title="Settings"
        description="System configuration, SLA rules and account security"
        actions={
          <Button variant="outline" onClick={() => setPwOpen(true)}>
            <KeyRound className="h-4 w-4" /> Change password
          </Button>
        }
      />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>System</CardTitle>
            <CardDescription>Read-only system information</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex justify-between">
              <span className="text-muted-foreground">Application</span>
              <span>{settings.system.app_name}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Environment</span>
              <Badge variant="outline">{settings.system.app_env}</Badge>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Session lifetime</span>
              <span>{settings.system.session_max_hours} hours</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Statuses</span>
              <span>{settings.system.status_options.join(", ")}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Urgency levels</span>
              <span>{settings.system.urgency_options.join(", ")}</span>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Notifications</CardTitle>
            <CardDescription>WhatsApp notification configuration</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex justify-between">
              <span className="text-muted-foreground">Acknowledgement replies</span>
              <Badge variant={settings.notifications.whatsapp_ack_enabled ? "success" : "outline"}>
                {settings.notifications.whatsapp_ack_enabled ? "Enabled" : "Disabled"}
              </Badge>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Resolution notifications</span>
              <Badge variant={settings.notifications.whatsapp_resolution_notify_enabled ? "success" : "outline"}>
                {settings.notifications.whatsapp_resolution_notify_enabled ? "Enabled" : "Disabled"}
              </Badge>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Ack confidence threshold</span>
              <span>{settings.notifications.ack_confidence_threshold}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Admin WhatsApp DMs</span>
              <Badge variant={settings.reporter_communication.whatsapp_admin_dm_enabled ? "success" : "outline"}>
                {settings.reporter_communication.whatsapp_admin_dm_enabled ? "Enabled" : "Disabled"}
              </Badge>
            </div>
            <p className="pt-2 text-xs text-muted-foreground">
              Notification toggles are controlled by backend environment variables and shown here read-only.
            </p>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Issue options</CardTitle>
            <CardDescription>Categories and locations currently in use</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4 text-sm">
            <div>
              <p className="mb-2 text-muted-foreground">Categories</p>
              <div className="flex flex-wrap gap-2">
                {settings.system.categories.length === 0 ? (
                  <span className="text-muted-foreground">None yet</span>
                ) : (
                  settings.system.categories.map((c) => <Badge key={c} variant="secondary">{c}</Badge>)
                )}
              </div>
            </div>
            <div>
              <p className="mb-2 text-muted-foreground">Locations</p>
              <div className="flex flex-wrap gap-2">
                {settings.system.locations.length === 0 ? (
                  <span className="text-muted-foreground">None yet</span>
                ) : (
                  settings.system.locations.map((l) => <Badge key={l} variant="outline">{l}</Badge>)
                )}
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader className="flex flex-row items-start justify-between space-y-0">
            <div>
              <CardTitle className="flex items-center gap-2">
                <Gauge className="h-4 w-4" /> SLA & follow-up
              </CardTitle>
              <CardDescription>
                Per-urgency response/resolution deadlines, reminders and escalation timing.
              </CardDescription>
            </div>
            {isSuper && dirty ? (
              <Button size="sm" onClick={saveSla} disabled={saving}>
                <Check className="mr-1 h-4 w-4" /> {saving ? "Saving..." : "Save changes"}
              </Button>
            ) : isSuper ? (
              <Badge variant="outline" className="items-center gap-1"><Pencil className="h-3 w-3" /> Editable</Badge>
            ) : null}
          </CardHeader>
          <CardContent className="space-y-6">
            <div>
              <p className="mb-2 text-sm font-medium">Default policies (minutes)</p>
              <div className="overflow-x-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Urgency</TableHead>
                      <TableHead>Enabled</TableHead>
                      <TableHead>Response</TableHead>
                      <TableHead>Resolution</TableHead>
                      <TableHead>First reminder</TableHead>
                      <TableHead>First escalation</TableHead>
                      <TableHead>Repeat escalation</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {URGENCY_ORDER.map((u) => {
                      const row = draft.find((p) => p.urgency === u);
                      if (!row) return null;
                      return (
                        <TableRow key={u}>
                          <TableCell className="font-medium capitalize">{u}</TableCell>
                          <TableCell>
                            {isSuper ? (
                              <input type="checkbox" checked={row.enabled} onChange={(e) => patchDraft(u, "enabled", e.target.checked)} className="h-4 w-4" />
                            ) : (
                              <Badge variant={row.enabled ? "success" : "outline"}>{row.enabled ? "On" : "Off"}</Badge>
                            )}
                          </TableCell>
                          {(["response_minutes", "resolution_minutes", "first_reminder_minutes", "first_escalation_minutes", "repeat_escalation_minutes"] as const).map((f) => (
                            <TableCell key={f}>
                              {isSuper ? (
                                <Input type="number" min={0} value={row[f]} onChange={(e) => patchDraft(u, f, Math.max(0, Number(e.target.value) || 0))} className="h-8 w-28" />
                              ) : (
                                <span className="text-sm">{row[f]}</span>
                              )}
                            </TableCell>
                          ))}
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
              {isSuper && (
                <p className="mt-2 text-xs text-muted-foreground">
                  Changes apply to issues created after saving; existing issues keep their current deadlines.
                </p>
              )}
            </div>

            <div className="grid gap-6 md:grid-cols-3">
              <div>
                <p className="mb-2 text-sm font-medium">Escalation</p>
                <div className="space-y-2 text-sm">
                  <div className="flex justify-between"><span className="text-muted-foreground">Max level</span><span>{sla.escalation.max_level}</span></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Level 1</span><span className="capitalize">{sla.escalation.level1}</span></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Level 2</span><span className="capitalize">{sla.escalation.level2}</span></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Level 3</span><span className="capitalize">{sla.escalation.level3}</span></div>
                  {sla.escalation.level3_email && (
                    <div className="flex justify-between"><span className="text-muted-foreground">Level 3 recipient</span><span>{sla.escalation.level3_email}</span></div>
                  )}
                </div>
              </div>
              <div>
                <p className="mb-2 text-sm font-medium">Waiting policy</p>
                <div className="space-y-2 text-sm">
                  <div className="flex justify-between"><span className="text-muted-foreground">Pause escalation</span><Badge variant={sla.waiting_policy.pause_escalation_on_waiting ? "success" : "outline"}>{sla.waiting_policy.pause_escalation_on_waiting ? "Yes" : "No"}</Badge></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Resolution clock runs</span><Badge variant={sla.waiting_policy.continue_resolution_on_waiting ? "success" : "outline"}>{sla.waiting_policy.continue_resolution_on_waiting ? "Yes" : "No"}</Badge></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Waiting reminder</span><span>{sla.waiting_policy.waiting_reminder_interval_minutes} min</span></div>
                </div>
              </div>
              <div>
                <p className="mb-2 text-sm font-medium">Notification policy</p>
                <div className="space-y-2 text-sm">
                  <div className="flex justify-between"><span className="text-muted-foreground">Dashboard</span><Badge variant={sla.notification_policy.dashboard_enabled ? "success" : "outline"}>{sla.notification_policy.dashboard_enabled ? "Enabled" : "Disabled"}</Badge></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">WhatsApp</span><Badge variant={sla.notification_policy.whatsapp_enabled ? "success" : "outline"}>{sla.notification_policy.whatsapp_enabled ? "Enabled" : "Disabled"}</Badge></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Evaluation</span><span>every {sla.notification_policy.evaluation_interval_seconds}s</span></div>
                  <div className="flex justify-between"><span className="text-muted-foreground">Due-soon window</span><span>{sla.notification_policy.due_soon_minutes} min</span></div>
                </div>
              </div>
            </div>
            {!isSuper && (
              <p className="text-xs text-muted-foreground">
                Only super admins can modify SLA timing rules. Escalation recipients and notification toggles are set through backend configuration.
              </p>
            )}
          </CardContent>
        </Card>
      </div>

      <Dialog open={pwOpen} onOpenChange={setPwOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Change password</DialogTitle>
            <DialogDescription>Your other sessions will be revoked.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-2">
              <Label>Current password</Label>
              <Input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} />
            </div>
            <div className="space-y-2">
              <Label>New password (min 10 chars)</Label>
              <Input type="password" value={next} onChange={(e) => setNext(e.target.value)} />
            </div>
          </div>
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setPwOpen(false)}>Cancel</Button>
            <Button onClick={submitPassword} disabled={busy || !current || next.length < 10}>Update</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
