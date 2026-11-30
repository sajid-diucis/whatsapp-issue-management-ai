"use client";

import * as React from "react";
import Link from "next/link";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Activity, Inbox } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { StatusBadge, UrgencyBadge } from "@/components/status-badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fetchActivity, fetchOverview } from "@/lib/api";
import type { Overview } from "@/lib/types";
import { timeAgo } from "@/lib/utils";

const STATUS_COLORS: Record<string, string> = {
  new: "#0ea5e9",
  assigned: "#f59e0b",
  in_progress: "#2563eb",
  waiting: "#94a3b8",
  resolved: "#10b981",
  closed: "#64748b",
};

const URGENCY_COLORS: Record<string, string> = {
  low: "#94a3b8",
  medium: "#0ea5e9",
  high: "#f59e0b",
  critical: "#ef4444",
  unknown: "#cbd5e1",
};

const CATEGORY_COLORS = [
  "#2563eb", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6",
  "#ec4899", "#14b8a6", "#f97316", "#6366f1", "#84cc16", "#06b6d4",
];

function StatCard({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardDescription>{label}</CardDescription>
        <CardTitle className="text-3xl">{value}</CardTitle>
      </CardHeader>
      {hint && <CardContent className="pt-0 text-xs text-muted-foreground">{hint}</CardContent>}
    </Card>
  );
}

export default function DashboardPage() {
  const [data, setData] = React.useState<Overview | null>(null);
  const [activity, setActivity] = React.useState<{ items: { id: number; message: string | null; kind: string; actor_name: string | null; created_at: string | null; issue_ref: string | null; issue_id: number }[] } | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(true);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [overview, feed] = await Promise.all([fetchOverview(), fetchActivity()]);
      setData(overview);
      setActivity(feed);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load overview");
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    load();
    // Lightweight polling keeps stats fresh without full reloads.
    const timer = window.setInterval(load, 60000);
    return () => window.clearInterval(timer);
  }, [load]);

  if (loading && !data) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-64" />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-72" />
          <Skeleton className="h-72" />
        </div>
      </div>
    );
  }

  if (error && !data) {
    return <ErrorState message={error} onRetry={load} />;
  }
  if (!data) return null;

  const { cards, charts, recent_issues } = data;
  const statusPie = charts.by_status.map((s) => ({
    name: s.status ?? "unknown",
    value: s.count,
    color: STATUS_COLORS[s.status ?? ""] ?? "#94a3b8",
  }));
  const urgencyPie = charts.by_urgency.map((u) => ({
    name: u.urgency ?? "unknown",
    value: u.count,
    color: URGENCY_COLORS[u.urgency ?? ""] ?? "#cbd5e1",
  }));
  const categoryData = charts.by_category
    .slice(0, 8)
    .map((c) => ({ name: c.category ?? "uncategorized", value: c.count }));
  const activityItems = activity?.items ?? [];

  return (
    <div>
      <PageHeader title="Overview" description="Live statistics from reported WhatsApp issues" />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        <StatCard label="Total issues" value={cards.total} />
        <StatCard label="New" value={cards.new} />
        <StatCard label="In progress" value={cards.active} />
        <StatCard label="Resolved" value={cards.resolved} />
        <StatCard label="Overdue" value={cards.overdue} hint={`No update in ${data.overdue_window_hours}h`} />
        <StatCard label="Reported today" value={cards.reported_today} />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Issues over time</CardTitle>
            <CardDescription>Last 14 days</CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={charts.over_time} margin={{ top: 5, right: 10, left: -20, bottom: 0 }}>
                <defs>
                  <linearGradient id="fillCount" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#2563eb" stopOpacity={0.3} />
                    <stop offset="100%" stopColor="#2563eb" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="date" tick={{ fontSize: 11 }} tickFormatter={(v: string) => v.slice(5)} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                <Tooltip />
                <Area type="monotone" dataKey="count" stroke="#2563eb" fill="url(#fillCount)" strokeWidth={2} />
              </AreaChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Issues by status</CardTitle>
          </CardHeader>
          <CardContent className="h-64">
            {statusPie.length === 0 ? (
              <EmptyChart />
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie data={statusPie} dataKey="value" nameKey="name" innerRadius={45} outerRadius={75} paddingAngle={2}>
                    {statusPie.map((entry, i) => (
                      <Cell key={i} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Issues by category</CardTitle>
            <CardDescription>Top categories</CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            {categoryData.length === 0 ? (
              <EmptyChart />
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={categoryData} margin={{ top: 5, right: 10, left: -25, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="name" tick={{ fontSize: 11 }} interval={0} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Bar dataKey="value" radius={[4, 4, 0, 0]}>
                    {categoryData.map((_, i) => (
                      <Cell key={i} fill={CATEGORY_COLORS[i % CATEGORY_COLORS.length]} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Urgency distribution</CardTitle>
          </CardHeader>
          <CardContent className="h-64">
            {urgencyPie.length === 0 ? (
              <EmptyChart />
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie data={urgencyPie} dataKey="value" nameKey="name" outerRadius={75} paddingAngle={2}>
                    {urgencyPie.map((entry, i) => (
                      <Cell key={i} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Recent issues</CardTitle>
          </CardHeader>
          <CardContent>
            {recent_issues.length === 0 ? (
              <div className="py-8 text-center text-sm text-muted-foreground">No issues reported yet.</div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Issue</TableHead>
                    <TableHead>Category</TableHead>
                    <TableHead>Urgency</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead className="text-right">Reports</TableHead>
                    <TableHead>Updated</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {recent_issues.map((issue) => (
                    <TableRow key={issue.id}>
                      <TableCell>
                        <Link href={`/issues/${issue.id}`} className="font-medium hover:underline">
                          {issue.ref_id}
                        </Link>
                        <p className="line-clamp-1 max-w-[260px] text-xs text-muted-foreground">
                          {issue.title ?? "Untitled"}
                        </p>
                      </TableCell>
                      <TableCell>{issue.category ?? "—"}</TableCell>
                      <TableCell>{issue.location ?? "—"}</TableCell>
                      <TableCell><UrgencyBadge urgency={issue.urgency} /></TableCell>
                      <TableCell><StatusBadge status={issue.status} /></TableCell>
                      <TableCell className="text-right">{issue.report_count}</TableCell>
                      <TableCell className="whitespace-nowrap">{timeAgo(issue.updated_at)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Activity className="h-4 w-4" /> Recent activity
            </CardTitle>
          </CardHeader>
          <CardContent>
            {activityItems.length === 0 ? (
              <div className="py-8 text-center text-sm text-muted-foreground">No activity yet.</div>
            ) : (
              <ul className="space-y-3">
                {activityItems.slice(0, 8).map((item) => (
                  <li key={item.id} className="flex items-start gap-2 text-sm">
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-primary" />
                    <div className="min-w-0">
                      <Link href={`/issues/${item.issue_id}`} className="hover:underline">
                        <span className="font-medium">{item.issue_ref ?? `#${item.issue_id}`}</span>
                      </Link>{" "}
                      <span className="text-muted-foreground">{item.message ?? item.kind}</span>
                      <p className="text-xs text-muted-foreground">{timeAgo(item.created_at)}</p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function EmptyChart() {
  return (
    <div className="flex h-full flex-col items-center justify-center text-center text-sm text-muted-foreground">
      <Inbox className="mb-2 h-6 w-6" />
      No data yet
    </div>
  );
}
