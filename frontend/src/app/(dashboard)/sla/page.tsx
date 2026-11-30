"use client";

import * as React from "react";
import Link from "next/link";
import { ArrowRight, RefreshCw } from "lucide-react";
import { useToast } from "@/components/toast";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/error-state";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { StatusBadge, UrgencyBadge } from "@/components/status-badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fetchSlaIssues, fetchSlaOverview } from "@/lib/api";
import type { SlaIssueRow, SlaIssuesPage, SlaOverview } from "@/lib/types";
import { formatDate } from "@/lib/utils";

const STATE_META: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "success" | "warning" | "info" | "muted" }> = {
  ON_TRACK: { label: "On track", variant: "success" },
  DUE_SOON: { label: "Due soon", variant: "warning" },
  BREACHED: { label: "Breached", variant: "destructive" },
  ESCALATED: { label: "Escalated", variant: "destructive" },
  PAUSED: { label: "Paused", variant: "muted" },
  COMPLETED: { label: "Completed", variant: "secondary" },
};

function SlaBadge({ state }: { state: string }) {
  const meta = STATE_META[state] ?? { label: state, variant: "muted" as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

function fmtSeconds(seconds: number | null, overdue: boolean): string {
  if (seconds === null) return "—";
  if (seconds >= 86400) return `${Math.floor(seconds / 86400)}d ${Math.floor((seconds % 86400) / 3600)}h`;
  if (seconds >= 3600) return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
  return `${Math.floor(seconds / 60)}m`;
}

function OverviewCard({ label, value, tone }: { label: string; value: number; tone?: string }) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className={`text-2xl ${tone ?? ""}`}>{value.toLocaleString()}</CardTitle>
        <p className="text-xs text-muted-foreground">{label}</p>
      </CardHeader>
    </Card>
  );
}

export default function SlaPage() {
  const { push } = useToast();
  const [overview, setOverview] = React.useState<SlaOverview | null>(null);
  const [issues, setIssues] = React.useState<SlaIssuesPage | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [query, setQuery] = React.useState({
    sla_state: "",
    urgency: "",
    status: "",
    unassigned: "",
    escalated: "",
    overdue_only: "",
    search: "",
  });
  const [page, setPage] = React.useState(1);
  const [loading, setLoading] = React.useState(true);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ovr, rows] = await Promise.all([
        fetchSlaOverview(),
        fetchSlaIssues({
          sla_state: query.sla_state || undefined,
          urgency: query.urgency || undefined,
          status: query.status || undefined,
          unassigned: query.unassigned ? query.unassigned === "true" : undefined,
          escalated: query.escalated ? query.escalated === "true" : undefined,
          overdue_only: query.overdue_only ? query.overdue_only === "true" : undefined,
          search: query.search || undefined,
          page,
          page_size: 25,
        }),
      ]);
      setOverview(ovr);
      setIssues(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load SLA data");
    } finally {
      setLoading(false);
    }
  }, [query, page]);

  React.useEffect(() => {
    load();
  }, [load]);

  const ovr = overview;
  const cards = [
    { label: "On track", value: ovr?.on_track ?? 0, tone: "text-emerald-600" },
    { label: "Due soon", value: ovr?.due_soon ?? 0, tone: "text-amber-600" },
    { label: "Breached", value: ovr?.breached ?? 0, tone: "text-red-600" },
    { label: "Escalated", value: ovr?.escalated ?? 0, tone: "text-red-700" },
    { label: "Waiting", value: ovr?.waiting ?? 0, tone: "text-slate-500" },
    { label: "Unassigned", value: ovr?.unassigned_open ?? 0, tone: "text-blue-600" },
  ];

  return (
    <div>
      <PageHeader
        title="SLA & Follow-up"
        description="Response and resolution deadlines, reminders and escalations"
        actions={
          <Button variant="outline" size="sm" onClick={load}>
            <RefreshCw className="h-4 w-4" /> Refresh
          </Button>
        }
      />

      {(error && !overview && !issues) ? <ErrorState message={error} onRetry={load} /> : null}

      <div className="grid gap-4 md:grid-cols-3 xl:grid-cols-6">
        {cards.map((c) => <OverviewCard key={c.label} {...c} />)}
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-4">
        {ovr ? (
          <Card className="lg:col-span-1">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Overdue by urgency</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-sm">
              {ovr.by_urgency.length === 0 ? (
                <p className="text-muted-foreground">No open issues</p>
              ) : (
                ovr.by_urgency.map((b) => (
                  <div key={b.urgency} className="flex items-center justify-between">
                    <span className="capitalize">{b.urgency}</span>
                    <span className="text-muted-foreground">
                      {b.overdue > 0 ? <span className="font-medium text-red-600">{b.overdue} overdue</span> : "on track"} · {b.open} open
                    </span>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        ) : (
          <Skeleton className="h-40 lg:col-span-1" />
        )}

        <Card className="lg:col-span-3">
          <CardHeader className="pb-3">
            <CardTitle className="text-sm">Filters</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-2 sm:grid-cols-3">
            <Select value={query.sla_state} onValueChange={(v) => { setQuery((q) => ({ ...q, sla_state: v })); setPage(1); }}>
              <SelectTrigger><SelectValue placeholder="SLA state" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all">All states</SelectItem>
                {Object.keys(STATE_META).map((s) => <SelectItem key={s} value={s}>{STATE_META[s].label}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={query.urgency} onValueChange={(v) => { setQuery((q) => ({ ...q, urgency: v })); setPage(1); }}>
              <SelectTrigger><SelectValue placeholder="Urgency" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all">All urgencies</SelectItem>
                {["low", "medium", "high", "critical", "unknown"].map((u) => <SelectItem key={u} value={u} className="capitalize">{u}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={query.status} onValueChange={(v) => { setQuery((q) => ({ ...q, status: v })); setPage(1); }}>
              <SelectTrigger><SelectValue placeholder="Status" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all">All statuses</SelectItem>
                {["new", "assigned", "in_progress", "waiting"].map((s) => <SelectItem key={s} value={s}>{s.replace("_", " ")}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={query.unassigned} onValueChange={(v) => { setQuery((q) => ({ ...q, unassigned: v })); setPage(1); }}>
              <SelectTrigger><SelectValue placeholder="Assignment" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all">Any assignment</SelectItem>
                <SelectItem value="true">Unassigned only</SelectItem>
                <SelectItem value="false">Assigned only</SelectItem>
              </SelectContent>
            </Select>
            <Select value={query.overdue_only} onValueChange={(v) => { setQuery((q) => ({ ...q, overdue_only: v })); setPage(1); }}>
              <SelectTrigger><SelectValue placeholder="Deadline" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all">Any deadline</SelectItem>
                <SelectItem value="true">Overdue only</SelectItem>
              </SelectContent>
            </Select>
            <Input
              placeholder="Search ref / title"
              value={query.search}
              onChange={(e) => {
                setQuery((q) => ({ ...q, search: e.target.value }));
                setPage(1);
              }}
            />
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardContent className="p-0">
          {loading && !issues ? (
            <div className="space-y-2 p-4">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : !issues || issues.items.length === 0 ? (
            <EmptyState title="No open issues with SLA tracking" />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Issue</TableHead>
                  <TableHead>State</TableHead>
                  <TableHead>Priority</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Assignee</TableHead>
                  <TableHead>Response deadline</TableHead>
                  <TableHead>Resolution deadline</TableHead>
                  <TableHead>Remaining / overdue</TableHead>
                  <TableHead>Esc.</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {issues.items.map((row: SlaIssueRow) => (
                  <TableRow key={row.id}>
                    <TableCell>
                      <Link href={`/issues/${row.id}`} className="flex items-center gap-1 font-medium hover:underline">
                        {row.ref_id} <ArrowRight className="h-3 w-3 text-muted-foreground" />
                      </Link>
                      <p className="max-w-[220px] truncate text-xs text-muted-foreground">{row.title}</p>
                    </TableCell>
                    <TableCell><SlaBadge state={row.sla_state} /></TableCell>
                    <TableCell><UrgencyBadge urgency={row.urgency} /></TableCell>
                    <TableCell><StatusBadge status={row.status} /></TableCell>
                    <TableCell>{row.assignee ? row.assignee.name || row.assignee.email : "—"}</TableCell>
                    <TableCell className="text-xs">{formatDate(row.response_deadline)}</TableCell>
                    <TableCell className="text-xs">{formatDate(row.resolution_deadline)}</TableCell>
                    <TableCell>
                      {row.overdue_seconds !== null && row.overdue_seconds !== undefined ? (
                        <span className="font-medium text-red-600">{fmtSeconds(row.overdue_seconds, true)} overdue</span>
                      ) : (
                        <span className="text-muted-foreground">{fmtSeconds(row.remaining_seconds, false)}</span>
                      )}
                    </TableCell>
                    <TableCell>{row.escalation_level > 0 ? <Badge variant="destructive">L{row.escalation_level}</Badge> : "—"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {issues && issues.pages > 1 ? (
        <div className="mt-4 flex items-center justify-between">
          <span className="text-sm text-muted-foreground">Page {issues.page} of {issues.pages} · {issues.total} issues</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={page >= issues.pages} onClick={() => setPage((p) => p + 1)}>Next</Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
