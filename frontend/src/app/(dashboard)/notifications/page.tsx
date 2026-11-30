"use client";

import * as React from "react";
import Link from "next/link";
import { ArrowRight, Bell, CheckCheck, RefreshCw } from "lucide-react";
import { useToast } from "@/components/toast";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/error-state";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fetchNotifications, markAllNotificationsRead, markNotificationRead } from "@/lib/api";
import type { AdminNotificationItem, NotificationsPage } from "@/lib/types";
import { formatDate } from "@/lib/utils";

const KIND_META: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "warning" | "info" | "success" | "muted" }> = {
  SLA_REMINDER: { label: "Reminder", variant: "warning" },
  SLA_BREACH: { label: "SLA breach", variant: "destructive" },
  ESCALATION: { label: "Escalation", variant: "destructive" },
  OVERDUE: { label: "Overdue", variant: "destructive" },
  WAITING_REMINDER: { label: "Waiting", variant: "info" },
  NOTIFICATION_FAILED: { label: "Delivery failed", variant: "destructive" },
  UNCONFIGURED_RECIPIENT: { label: "Unconfigured recipient", variant: "muted" },
  FOLLOWUP_CANCELLED: { label: "Cancelled", variant: "muted" },
  ISSUE_REOPENED: { label: "Reopened", variant: "info" },
};

function KindBadge({ kind }: { kind: string }) {
  const meta = KIND_META[kind] ?? { label: kind.replace(/_/g, " "), variant: "secondary" as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

function NotifRow({
  n,
  onRead,
}: {
  n: AdminNotificationItem;
  onRead: (id: number) => void;
}) {
  return (
    <TableRow className={n.read_at ? "" : "bg-sky-50/60"}>
      <TableCell className="max-w-[380px]">
        <div className="flex items-start gap-2">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              {!n.read_at && <span className="h-2 w-2 shrink-0 rounded-full bg-sky-500" title="Unread" />}
              <span className="truncate text-sm font-medium">{n.title ?? "Notification"}</span>
            </div>
            {n.body ? <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{n.body}</p> : null}
          </div>
        </div>
      </TableCell>
      <TableCell><KindBadge kind={n.kind} /></TableCell>
      <TableCell>
        {n.issue_ref ? (
          <Link href={`/issues/${n.issue_id ?? n.issue_ref}`} className="text-xs font-medium text-sky-600 hover:underline">
            {n.issue_ref}{n.issue_title ? ` · ${n.issue_title}` : ""}
          </Link>
        ) : (
          <span className="text-xs text-muted-foreground">—</span>
        )}
      </TableCell>
      <TableCell><Badge variant={n.level >= 3 ? "destructive" : n.level === 2 ? "warning" : "secondary"}>L{n.level}</Badge></TableCell>
      <TableCell className="whitespace-nowrap text-xs text-muted-foreground">{formatDate(n.created_at)}</TableCell>
      <TableCell className="text-right">
        {!n.read_at ? (
          <Button variant="outline" size="sm" onClick={() => onRead(n.id)}>Mark read</Button>
        ) : (
          <span className="text-xs text-muted-foreground">Read</span>
        )}
      </TableCell>
    </TableRow>
  );
}

export default function NotificationsPage() {
  const { push } = useToast();
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [data, setData] = React.useState<NotificationsPage | null>(null);
  const [unread, setUnread] = React.useState(0);
  const [page, setPage] = React.useState(1);
  const [marking, setMarking] = React.useState<number | null>(null);
  const [markAll, setMarkAll] = React.useState(false);

  const load = React.useCallback(async (pageNum: number) => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchNotifications({ page: pageNum, page_size: 25 });
      setData(res);
      setUnread(res.unread);
      setPage(pageNum);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load notifications");
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    void load(1);
  }, [load]);

  const handleRead = async (id: number) => {
    setMarking(id);
    try {
      await markNotificationRead(id);
      if (data) {
        setData({ ...data, items: data.items.map((x) => (x.id === id ? { ...x, read_at: new Date().toISOString() } : x)) });
        setUnread((u) => Math.max(0, u - 1));
      }
    } catch (e) {
      push("error", e instanceof Error ? e.message : "Failed to mark notification as read");
    } finally {
      setMarking(null);
    }
  };

  const handleReadAll = async () => {
    setMarkAll(true);
    try {
      await markAllNotificationsRead();
      if (data) {
        setData({ ...data, items: data.items.map((x) => ({ ...x, read_at: x.read_at ?? new Date().toISOString() })) });
        setUnread(0);
      }
      push("success", "All notifications marked as read");
    } catch (e) {
      push("error", e instanceof Error ? e.message : "Failed to mark all as read");
    } finally {
      setMarkAll(false);
    }
  };

  return (
    <div className="container mx-auto max-w-6xl px-4 py-8">
      <PageHeader
        title="Notifications"
        description="SLA reminders, escalations and follow-up delivery events."
        actions={
          <>
            {unread > 0 ? (
              <Button variant="outline" size="sm" onClick={handleReadAll} disabled={markAll}>
                <CheckCheck className="mr-1 h-4 w-4" /> Mark all read ({unread})
              </Button>
            ) : null}
            <Button variant="ghost" size="sm" onClick={() => void load(page)} disabled={loading}>
              <RefreshCw className="mr-1 h-4 w-4" /> Refresh
            </Button>
          </>
        }
      />

      {error ? (
        <ErrorState message={error ?? "Could not load notifications"} onRetry={() => void load(page)} />
      ) : loading && !data ? (
        <div className="space-y-2">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-14 w-full" />
          ))}
        </div>
      ) : data && data.items.length === 0 ? (
        <Card>
          <CardContent className="pt-6">
            <EmptyState title="No notifications" description="Follow-up reminders and escalations will appear here." />
          </CardContent>
        </Card>
      ) : data ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-3">
            <CardTitle className="text-sm font-medium flex items-center gap-2">
              <Bell className="h-4 w-4 text-muted-foreground" />
              {unread > 0 ? `${unread} unread` : "All caught up"} · {data.total} total
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Message</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Issue</TableHead>
                  <TableHead>Level</TableHead>
                  <TableHead>Time</TableHead>
                  <TableHead className="text-right">Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.items.map((n) => (
                  <NotifRow key={n.id} n={n} onRead={(id) => void (marking === null && handleRead(id))} />
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      ) : null}

      {data && data.pages > 1 ? (
        <div className="mt-4 flex items-center justify-between">
          <span className="text-sm text-muted-foreground">Page {data.page} of {data.pages}</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={data.page <= 1} onClick={() => void load(data.page - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={data.page >= data.pages} onClick={() => void load(data.page + 1)}>Next</Button>
          </div>
        </div>
      ) : null}

      <div className="mt-4">
        <Link href="/sla" className="inline-flex items-center gap-1 text-sm font-medium text-sky-600 hover:underline">
          View SLA follow-up history <ArrowRight className="h-3 w-3" />
        </Link>
      </div>
    </div>
  );
}
