"use client";

import * as React from "react";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, CheckCircle2, FileText, Gauge, History, MessageSquare, Paperclip, RotateCcw, Send, User, UserPlus } from "lucide-react";
import { useAuth } from "@/components/auth-guard";
import { useToast } from "@/components/toast";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/error-state";
import { StatusBadge, UrgencyBadge, statusLabel } from "@/components/status-badge";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { addComment, assignIssue, changeIssueStatus, contactReporter, evidenceDownloadUrl, fetchIssue, fetchIssueCommunication, fetchTeam, reopenIssue, resolveIssue } from "@/lib/api";
import { ApiError } from "@/lib/api";
import type { Issue, TeamMember } from "@/lib/types";
import { formatDate, reporterPhoneNumber } from "@/lib/utils";

const STATUS_OPTIONS = ["new", "assigned", "in_progress", "waiting", "resolved", "closed"];

const SLA_STATE_META: Record<string, { label: string; variant: "success" | "warning" | "destructive" | "muted" | "secondary" | "info" | "default" }> = {
  ON_TRACK: { label: "On track", variant: "success" },
  DUE_SOON: { label: "Due soon", variant: "warning" },
  BREACHED: { label: "Breached", variant: "destructive" },
  ESCALATED: { label: "Escalated", variant: "destructive" },
  PAUSED: { label: "Paused", variant: "muted" },
  COMPLETED: { label: "Completed", variant: "secondary" },
};

function SlaStateBadge({ state }: { state: string }) {
  const meta = SLA_STATE_META[state] ?? { label: state.replace(/_/g, " "), variant: "secondary" as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export default function IssueDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const { admin } = useAuth();
  const { push } = useToast();

  const [issue, setIssue] = React.useState<Issue | null>(null);
  const [team, setTeam] = React.useState<TeamMember[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);

  const [assignOpen, setAssignOpen] = React.useState(false);
  const [assigneeId, setAssigneeId] = React.useState<string>("");
  const [statusOpen, setStatusOpen] = React.useState(false);
  const [statusValue, setStatusValue] = React.useState<string>("");
  const [statusNote, setStatusNote] = React.useState("");
  const [resolveOpen, setResolveOpen] = React.useState(false);
  const [resolveNote, setResolveNote] = React.useState("");
  const [reopenOpen, setReopenOpen] = React.useState(false);
  const [reopenNote, setReopenNote] = React.useState("");
  const [commentBody, setCommentBody] = React.useState("");
  const [contactOpen, setContactOpen] = React.useState(false);
  const [contactText, setContactText] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [fullHistory, setFullHistory] = React.useState(false);

  const canWrite = admin ? ["super_admin", "admin"].includes(admin.role) : false;

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchIssue(params.id);
      setIssue(data);
      fetchTeam().then((t) => setTeam(t.items)).catch(() => {});
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load issue");
    } finally {
      setLoading(false);
    }
  }, [params.id]);

  React.useEffect(() => {
    load();
  }, [load]);

  async function showFullHistory() {
    try {
      const data = await fetchIssueCommunication(params.id, 0);
      setIssue((prev) =>
        prev
          ? { ...prev, detail: prev.detail ? { ...prev.detail, communication: data.items } : prev.detail }
          : prev
      );
      setFullHistory(true);
    } catch (err) {
      push("error", err instanceof Error ? err.message : "Failed to load full history");
    }
  }

  function showRecentOnly() {
    setFullHistory(false);
    load();
  }

  if (loading && !issue) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <div className="grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-64 lg:col-span-2" />
          <Skeleton className="h-64" />
        </div>
      </div>
    );
  }
  if (error && !issue) return <ErrorState message={error} onRetry={load} />;
  if (!issue) return null;
  const currentIssueId = issue.id;


  async function run(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    try {
      const updated = (await action()) as Issue;
      setIssue(updated);
      setFullHistory(false);
      push("success", success);
      setAssignOpen(false);
      setStatusOpen(false);
      setResolveOpen(false);
      setReopenOpen(false);
    } catch (err) {
      const msg = err instanceof ApiError ? String(err.detail ?? err.message) : "Action failed";
      push("error", msg);
    } finally {
      setBusy(false);
    }
  }

  function submitAssign() {
    if (!assigneeId) return;
    run(() => assignIssue(currentIssueId, Number(assigneeId)), "Issue assigned");
  }

  function unassign() {
    run(() => assignIssue(currentIssueId, null), "Issue unassigned");
  }

  function submitStatus() {
    if (!statusValue) return;
    run(() => changeIssueStatus(currentIssueId, statusValue, statusNote || undefined), `Status changed to ${statusValue.replace("_", " ")}`);
  }

  function submitResolve() {
    run(() => resolveIssue(currentIssueId, resolveNote || undefined), "Issue resolved");
  }

  function submitReopen() {
    run(() => reopenIssue(currentIssueId, reopenNote || undefined), "Issue reopened");
  }

  async function submitContact() {
    if (!contactText.trim()) return;
    setBusy(true);
    try {
      await contactReporter(currentIssueId, contactText.trim());
      push("success", "Message queued for the reporter");
      setContactOpen(false);
      setContactText("");
      load();
    } catch (err) {
      push("error", err instanceof ApiError ? String(err.detail ?? err.message) : "Failed to queue message");
    } finally {
      setBusy(false);
    }
  }

  async function submitComment() {
    if (!commentBody.trim()) return;
    setBusy(true);
    try {
      const updated = await addComment(currentIssueId, commentBody.trim());
      setIssue(updated);
      setCommentBody("");
      push("success", "Comment added");
    } catch (err) {
      push("error", err instanceof ApiError ? String(err.detail ?? err.message) : "Failed to add comment");
    } finally {
      setBusy(false);
    }
  }


  const detail = issue.detail;
  const repPhone = detail?.reporter
    ? reporterPhoneNumber(
        detail.reporter.phone_normalized,
        detail.reporter.resolved_phone,
        detail.reporter.phone_is_lid,
      )
    : { number: null, temporary: false };

  return (
    <div>
      <button
        onClick={() => router.push("/issues")}
        className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" /> Back to issues
      </button>

      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight">{issue.ref_id}</h1>
            <StatusBadge status={issue.status} />
          </div>
          <p className="mt-1 text-lg">{issue.title ?? "Untitled issue"}</p>
          {issue.description && <p className="mt-1 max-w-3xl text-sm text-muted-foreground">{issue.description}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {canWrite && detail?.reporter && (
            <Button variant="outline" size="sm" onClick={() => { setContactText(""); setContactOpen(true); }}>
              <Send className="h-4 w-4" /> Contact reporter
            </Button>
          )}
          {canWrite && (
            <>
              <Button variant="outline" size="sm" onClick={() => { setAssigneeId(issue.assignee ? String(issue.assignee.id) : ""); setAssignOpen(true); }}>
                <UserPlus className="h-4 w-4" /> Assign
              </Button>
              <Button variant="outline" size="sm" onClick={() => { setStatusValue(issue.status); setStatusNote(""); setStatusOpen(true); }}>
                <History className="h-4 w-4" /> Change status
              </Button>
              {issue.status === "resolved" || issue.status === "closed" ? (
                <Button variant="outline" size="sm" onClick={() => setReopenOpen(true)}>
                  <RotateCcw className="h-4 w-4" /> Reopen
                </Button>
              ) : (
                <Button variant="destructive" size="sm" onClick={() => setResolveOpen(true)}>
                  <CheckCircle2 className="h-4 w-4" /> Resolve
                </Button>
              )}
            </>
          )}
        </div>
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card>
            <CardHeader>
              <CardTitle>Linked reports</CardTitle>
              <CardDescription>{issue.report_count} report(s) from WhatsApp</CardDescription>
            </CardHeader>
            <CardContent>
              {detail && detail.reports.length === 0 ? (
                <p className="py-6 text-center text-sm text-muted-foreground">No linked reports.</p>
              ) : (
                <ul className="space-y-3">
                  {(detail?.reports ?? []).map((report) => (
                    <li key={report.id} className="rounded-lg border p-3">
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <Badge variant={report.is_source ? "default" : "secondary"}>
                          {report.is_source ? "Original" : "Additional"}
                        </Badge>
                        <span>{report.channel_type === "group" ? "Group" : "Private"} message</span>
                        <span>·</span>
                        <span>{formatDate(report.received_at)}</span>
                        {report.language && <span>· {report.language}</span>}
                      </div>
                      <p className="mt-2 text-sm">{report.text}</p>
                      {report.sender_id && (
                        <p className="mt-1 text-xs text-muted-foreground">Reporter: {report.sender_id}</p>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Paperclip className="h-4 w-4" /> Evidence
              </CardTitle>
              <CardDescription>Images attached to this issue</CardDescription>
            </CardHeader>
            <CardContent>
              {!detail || detail.evidence.length === 0 ? (
                <p className="py-4 text-center text-sm text-muted-foreground">No attachments yet.</p>
              ) : (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  {detail.evidence.map((ev) => (
                    <a
                      key={ev.id}
                      href={evidenceDownloadUrl(ev.id)}
                      target="_blank"
                      rel="noreferrer"
                      className="group block overflow-hidden rounded-lg border"
                    >
                      <div className="flex h-24 items-center justify-center bg-muted/40">
                        {ev.mime_type?.startsWith("image/") ? (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img src={evidenceDownloadUrl(ev.id)} alt={ev.filename ?? "evidence"} className="h-full w-full object-cover" />
                        ) : (
                          <FileText className="h-6 w-6 text-muted-foreground" />
                        )}
                      </div>
                      <p className="truncate px-2 py-1 text-xs">{ev.filename ?? ev.provider_message_id}</p>
                      <p className="px-2 pb-2 text-[10px] text-muted-foreground">
                        {ev.source === "group" ? "Group" : "Private"} · {formatDate(ev.created_at)}
                        {ev.reporter_name ? ` · ${ev.reporter_name}` : ""}
                      </p>
                    </a>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex w-full items-center justify-between gap-2">
                <span className="flex items-center gap-2">
                  <MessageSquare className="h-4 w-4" /> Communication
                </span>
                <Button variant="outline" size="sm" onClick={fullHistory ? showRecentOnly : showFullHistory}>
                  <History className="h-4 w-4" />
                  {fullHistory ? "Show recent only" : "Show full history"}
                </Button>
              </CardTitle>
              <CardDescription>
                {fullHistory
                  ? "Complete reporter conversation history"
                  : "Reporter conversation history (last 10 minutes)"}
              </CardDescription>
            </CardHeader>
            <CardContent>
              {(detail?.communication ?? []).length === 0 ? (
                <p className="py-4 text-center text-sm text-muted-foreground">No messages yet.</p>
              ) : (
                <ul className="space-y-3">
                  {(detail?.communication ?? []).map((item) => (
                    <li
                      key={item.id}
                      className={`rounded-lg border p-3 ${item.direction === "outbound" ? "border-primary/30 bg-primary/5" : "bg-muted/20"}`}
                    >
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <Badge variant={item.direction === "outbound" ? "secondary" : "outline"}>
                          {item.direction === "outbound" ? "Sent" : "Received"}
                        </Badge>
                        <span>{item.kind.replace(/_/g, " ")}</span>
                        <span>· {formatDate(item.created_at)}</span>
                        {item.status && <span>· {item.status}</span>}
                      </div>
                      {item.text && <p className="mt-2 text-sm whitespace-pre-wrap">{item.text}</p>}
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <MessageSquare className="h-4 w-4" /> Internal notes
              </CardTitle>
              <CardDescription>Dashboard-only. Never sent to WhatsApp.</CardDescription>
            </CardHeader>
            <CardContent>
              {canWrite && (
                <div className="mb-4 space-y-2">
                  <Textarea
                    placeholder="Add an internal note…"
                    value={commentBody}
                    onChange={(e) => setCommentBody(e.target.value)}
                  />
                  <Button size="sm" onClick={submitComment} disabled={busy || !commentBody.trim()}>
                    <Send className="h-4 w-4" /> Add note
                  </Button>
                </div>
              )}
              {(detail?.comments ?? []).length === 0 ? (
                <p className="py-4 text-center text-sm text-muted-foreground">No internal notes yet.</p>
              ) : (
                <ul className="space-y-3">
                  {(detail?.comments ?? []).map((comment) => (
                    <li key={comment.id} className="rounded-lg border bg-muted/30 p-3">
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <span className="font-medium text-foreground">{comment.author_name ?? "Admin"}</span>
                        <span>· {formatDate(comment.created_at)}</span>
                      </div>
                      <p className="mt-1 text-sm whitespace-pre-wrap">{comment.body}</p>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Details</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <div>
                <p className="text-xs text-muted-foreground">Category</p>
                <p>{issue.category ?? "—"}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Location</p>
                <p>{issue.location ?? "—"}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Urgency</p>
                <UrgencyBadge urgency={issue.urgency} />
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Assigned to</p>
                <p>{issue.assignee ? issue.assignee.name ?? issue.assignee.email : "Unassigned"}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Created</p>
                <p>{formatDate(issue.created_at)}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Last updated</p>
                <p>{formatDate(issue.updated_at)}</p>
              </div>
              {issue.resolved_at && (
                <div>
                  <p className="text-xs text-muted-foreground">Resolved at</p>
                  <p>{formatDate(issue.resolved_at)}</p>
                </div>
              )}
            </CardContent>
          </Card>

          {detail?.reporter && (
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <User className="h-4 w-4" /> Reporter
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <div>
                  <p className="text-xs text-muted-foreground">Name</p>
                  <p>{detail.reporter.profile_name ?? "—"}</p>
                </div>
                <div>
                  <p className="text-xs text-muted-foreground">WhatsApp number</p>
                  <p className="break-all font-medium">
                    {repPhone.number ?? "\u2014"}
                    {repPhone.temporary && (
                      <span className="ml-1 text-xs font-normal text-muted-foreground">
                        (temporary ID)
                      </span>
                    )}
                  </p>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted-foreground">Total reports</span>
                  <span>{detail.reporter.report_count}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted-foreground">Pending follow-up</span>
                  {detail.reporter.pending_followup ? (
                    <Badge variant="warning">Yes</Badge>
                  ) : (
                    <Badge variant="secondary">No</Badge>
                  )}
                </div>
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Gauge className="h-4 w-4" /> SLA & follow-up
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              {!detail?.sla ? (
                <p className="text-sm text-muted-foreground">No SLA tracking yet.</p>
              ) : (
                <>
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-muted-foreground">State</span>
                    <SlaStateBadge state={detail.sla.state} />
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground">First response</p>
                    <p>{formatDate(detail.sla.first_response_at)}</p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground">Response deadline</p>
                    <p>{formatDate(detail.sla.response_deadline)}</p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground">Resolution deadline</p>
                    <p>{formatDate(detail.sla.resolution_deadline)}</p>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-muted-foreground">Escalation</span>
                    <span>{detail.sla.escalation_level > 0 ? `Level ${detail.sla.escalation_level}` : "None"}</span>
                  </div>
                  {detail.sla.waiting_started_at ? (
                    <div>
                      <p className="text-xs text-muted-foreground">Waiting since</p>
                      <p>{formatDate(detail.sla.waiting_started_at)}</p>
                      {detail.sla.waiting_reason ? <p className="mt-0.5 text-xs text-muted-foreground">{detail.sla.waiting_reason}</p> : null}
                    </div>
                  ) : null}
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-muted-foreground">Resolution cycle</span>
                    <span>{detail.sla.resolution_cycle}</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-muted-foreground">Follow-up events</span>
                    <span>{detail.sla.followup_event_count}</span>
                  </div>
                </>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Activity timeline</CardTitle>
            </CardHeader>
            <CardContent>
              {(detail?.timeline ?? []).length === 0 ? (
                <p className="py-4 text-center text-sm text-muted-foreground">No activity yet.</p>
              ) : (
                <ol className="relative space-y-3 border-l pl-4">
                  {(detail?.timeline ?? []).map((item) => (
                    <li key={item.id} className="relative">
                      <span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full bg-primary" />
                      <p className="text-sm">{item.message ?? item.kind}</p>
                      <p className="text-xs text-muted-foreground">
                        {item.actor_name ?? item.actor_type ?? "system"} · {formatDate(item.created_at)}
                      </p>
                    </li>
                  ))}
                </ol>
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Assign dialog */}
      <Dialog open={assignOpen} onOpenChange={setAssignOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Assign issue</DialogTitle>
            <DialogDescription>Choose a team member to own this issue.</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label>Assignee</Label>
            <Select value={assigneeId} onValueChange={setAssigneeId}>
              <SelectTrigger><SelectValue placeholder="Select a team member" /></SelectTrigger>
              <SelectContent>
                {team.filter((m) => m.is_active).map((m) => (
                  <SelectItem key={m.id} value={String(m.id)}>
                    {m.name ?? m.email} ({m.email})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <DialogFooter className="gap-2">
            {issue.assignee && (
              <Button variant="ghost" onClick={unassign} disabled={busy} className="mr-auto">
                Unassign
              </Button>
            )}
            <Button variant="outline" onClick={() => setAssignOpen(false)}>Cancel</Button>
            <Button onClick={submitAssign} disabled={busy || !assigneeId}>Assign</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Status dialog */}
      <Dialog open={statusOpen} onOpenChange={setStatusOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Change status</DialogTitle>
            <DialogDescription>
              Current: {statusLabel(issue.status)}. Transitions are validated by the backend.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-2">
              <Label>New status</Label>
              <Select value={statusValue} onValueChange={setStatusValue}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  {STATUS_OPTIONS.filter((s) => s !== issue.status).map((s) => (
                    <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>Note (optional)</Label>
              <Textarea value={statusNote} onChange={(e) => setStatusNote(e.target.value)} />
            </div>
          </div>
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setStatusOpen(false)}>Cancel</Button>
            <Button onClick={submitStatus} disabled={busy || !statusValue}>Save</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Resolve dialog */}
      <Dialog open={resolveOpen} onOpenChange={setResolveOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Resolve issue {issue.ref_id}?</DialogTitle>
            <DialogDescription>
              This marks the issue resolved and (when enabled) notifies the reporter on WhatsApp. This action is logged.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label>Resolution note (optional)</Label>
            <Textarea value={resolveNote} onChange={(e) => setResolveNote(e.target.value)} placeholder="What was done to fix it?" />
          </div>
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setResolveOpen(false)}>Cancel</Button>
            <Button variant="destructive" onClick={submitResolve} disabled={busy}>Resolve issue</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Reopen dialog */}
      <Dialog open={reopenOpen} onOpenChange={setReopenOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reopen issue {issue.ref_id}?</DialogTitle>
            <DialogDescription>The issue will move back to In Progress.</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label>Note (optional)</Label>
            <Textarea value={reopenNote} onChange={(e) => setReopenNote(e.target.value)} />
          </div>
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setReopenOpen(false)}>Cancel</Button>
            <Button onClick={submitReopen} disabled={busy}>Reopen</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Contact reporter dialog */}
      <Dialog open={contactOpen} onOpenChange={setContactOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Contact reporter</DialogTitle>
            <DialogDescription>
              Send a personal WhatsApp message to the reporter of {issue.ref_id}.
              {detail?.reporter
                ? ` Destination: ${repPhone.number ?? (detail.reporter.whatsapp_jid ?? "unknown number")}${repPhone.temporary ? " (temporary ID)" : ""}`
                : ""}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label>Message</Label>
            <Textarea
              value={contactText}
              onChange={(e) => setContactText(e.target.value)}
              placeholder="Type your message to the reporter…"
            />
          </div>
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setContactOpen(false)}>Cancel</Button>
            <Button onClick={submitContact} disabled={busy || !contactText.trim()}>
              <Send className="h-4 w-4" /> Send message
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
