"use client";

import * as React from "react";
import { UserPlus, KeyRound, Power, RotateCcw, Trash2 } from "lucide-react";
import { useAuth, RequireRole } from "@/components/auth-guard";
import { useToast } from "@/components/toast";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/error-state";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { createTeamMember, deactivateTeamMember, fetchTeam, reactivateTeamMember, resetTeamPassword, updateTeamMember } from "@/lib/api";
import { ApiError } from "@/lib/api";
import type { TeamMember } from "@/lib/types";
import { formatDate } from "@/lib/utils";

function RoleBadge({ role }: { role: string }) {
  const variant =
    role === "super_admin"
      ? "destructive"
      : role === "admin"
        ? "default"
        : "secondary";
  return <Badge variant={variant as "destructive" | "default" | "secondary"}>{role}</Badge>;
}

export default function TeamPage() {
  const { admin } = useAuth();
  const { push } = useToast();
  const [members, setMembers] = React.useState<TeamMember[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);

  const [createOpen, setCreateOpen] = React.useState(false);
  const [createForm, setCreateForm] = React.useState({ email: "", name: "", role: "admin", password: "" });
  const [resetTarget, setResetTarget] = React.useState<TeamMember | null>(null);
  const [resetPassword, setResetPassword] = React.useState("");
  const [busy, setBusy] = React.useState(false);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchTeam();
      setMembers(data.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load team");
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    load();
  }, [load]);

  function errMessage(err: unknown) {
    return err instanceof ApiError ? String(err.detail ?? err.message) : "Action failed";
  }

  async function submitCreate() {
    setBusy(true);
    try {
      await createTeamMember({ email: createForm.email, name: createForm.name || null, role: createForm.role, password: createForm.password });
      push("success", "Team member created");
      setCreateOpen(false);
      setCreateForm({ email: "", name: "", role: "admin", password: "" });
      load();
    } catch (err) {
      push("error", errMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function toggleActive(member: TeamMember) {
    try {
      if (member.is_active) {
        await deactivateTeamMember(member.id);
        push("success", `${member.email} deactivated`);
      } else {
        await reactivateTeamMember(member.id);
        push("success", `${member.email} reactivated`);
      }
      load();
    } catch (err) {
      push("error", errMessage(err));
    }
  }

  async function submitReset() {
    if (!resetTarget) return;
    setBusy(true);
    try {
      await resetTeamPassword(resetTarget.id, resetPassword);
      push("success", "Password reset");
      setResetTarget(null);
      setResetPassword("");
    } catch (err) {
      push("error", errMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function changeRole(member: TeamMember, role: string) {
    try {
      await updateTeamMember(member.id, { role });
      push("success", "Role updated");
      load();
    } catch (err) {
      push("error", errMessage(err));
    }
  }

  return (
    <RequireRole role="super_admin">
      <div>
        <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">Team</h1>
            <p className="mt-1 text-sm text-muted-foreground">Manage dashboard administrators and roles.</p>
          </div>
          <Button onClick={() => setCreateOpen(true)}>
            <UserPlus className="h-4 w-4" /> Add member
          </Button>
        </div>

        {loading ? (
          <Card><CardContent className="space-y-3 p-4">
            {Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-10" />)}
          </CardContent></Card>
        ) : error ? (
          <ErrorState message={error} onRetry={load} />
        ) : (
          <Card>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Member</TableHead>
                    <TableHead>Role</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead className="text-center">Open issues</TableHead>
                    <TableHead>Last login</TableHead>
                    <TableHead className="text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {members.map((member) => (
                    <TableRow key={member.id}>
                      <TableCell>
                        <p className="font-medium">{member.name ?? member.email}</p>
                        <p className="text-xs text-muted-foreground">{member.email}</p>
                      </TableCell>
                      <TableCell>
                        {member.id === admin?.id ? (
                          <RoleBadge role={member.role} />
                        ) : (
                          <Select value={member.role} onValueChange={(v) => changeRole(member, v)}>
                            <SelectTrigger className="h-7 w-32"><SelectValue /></SelectTrigger>
                            <SelectContent>
                              <SelectItem value="super_admin">super_admin</SelectItem>
                              <SelectItem value="admin">admin</SelectItem>
                              <SelectItem value="viewer">viewer</SelectItem>
                            </SelectContent>
                          </Select>
                        )}
                      </TableCell>
                      <TableCell>
                        <Badge variant={member.is_active ? "success" : "outline"}>
                          {member.is_active ? "Active" : "Inactive"}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-center">{member.open_issue_count ?? 0}</TableCell>
                      <TableCell className="whitespace-nowrap">{formatDate(member.last_login_at)}</TableCell>
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-1">
                          <Button variant="ghost" size="icon" title="Reset password" onClick={() => { setResetTarget(member); setResetPassword(""); }}>
                            <KeyRound className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            title={member.is_active ? "Deactivate" : "Reactivate"}
                            disabled={member.id === admin?.id}
                            onClick={() => toggleActive(member)}
                          >
                            {member.is_active ? <Power className="h-4 w-4" /> : <RotateCcw className="h-4 w-4" />}
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        )}
      </div>

      {/* Create dialog */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add team member</DialogTitle>
            <DialogDescription>Create a dashboard account with a role-based level of access.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-2">
              <Label>Email</Label>
              <Input type="email" value={createForm.email} onChange={(e) => setCreateForm({ ...createForm, email: e.target.value })} />
            </div>
            <div className="space-y-2">
              <Label>Name (optional)</Label>
              <Input value={createForm.name} onChange={(e) => setCreateForm({ ...createForm, name: e.target.value })} />
            </div>
            <div className="space-y-2">
              <Label>Role</Label>
              <Select value={createForm.role} onValueChange={(v) => setCreateForm({ ...createForm, role: v })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="super_admin">super_admin</SelectItem>
                  <SelectItem value="admin">admin</SelectItem>
                  <SelectItem value="viewer">viewer</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>Password (min 10 chars)</Label>
              <Input type="password" value={createForm.password} onChange={(e) => setCreateForm({ ...createForm, password: e.target.value })} />
            </div>
          </div>
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button onClick={submitCreate} disabled={busy || !createForm.email || createForm.password.length < 10}>Create</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Reset password dialog */}
      <Dialog open={resetTarget !== null} onOpenChange={(open) => { if (!open) setResetTarget(null); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reset password</DialogTitle>
            <DialogDescription>For {resetTarget?.email}. Their active sessions will be revoked.</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label>New password (min 10 chars)</Label>
            <Input type="password" value={resetPassword} onChange={(e) => setResetPassword(e.target.value)} />
          </div>
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setResetTarget(null)}>Cancel</Button>
            <Button onClick={submitReset} disabled={busy || resetPassword.length < 10}>Reset</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </RequireRole>
  );
}
