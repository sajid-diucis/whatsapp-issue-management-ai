"use client";

import * as React from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { fetchAnalytics } from "@/lib/api";
import type { Analytics } from "@/lib/types";

const CATEGORY_COLORS = [
  "#2563eb", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6",
  "#ec4899", "#14b8a6", "#f97316", "#6366f1", "#84cc16", "#06b6d4",
];

const STATUS_COLORS: Record<string, string> = {
  new: "#0ea5e9",
  assigned: "#f59e0b",
  in_progress: "#2563eb",
  waiting: "#94a3b8",
  resolved: "#10b981",
  closed: "#64748b",
};

function StatCard({ label, value }: { label: string; value: string | number }) {
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardDescription>{label}</CardDescription>
        <CardTitle className="text-3xl">{typeof value === "number" ? value.toLocaleString() : value}</CardTitle>
      </CardHeader>
    </Card>
  );
}

export default function AnalyticsPage() {
  const [data, setData] = React.useState<Analytics | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    setError(null);
    try {
      setData(await fetchAnalytics());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load analytics");
    }
  }, []);

  React.useEffect(() => {
    load();
  }, [load]);

  if (error && !data) return <ErrorState message={error} onRetry={load} />;
  if (!data) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-24" />)}
        </div>
        <Skeleton className="h-80" />
      </div>
    );
  }

  const daily = data.over_time.daily.slice(-30);
  const statusData = data.by_status.map((s) => ({
    name: s.status ?? "unknown",
    value: s.count,
    color: STATUS_COLORS[s.status ?? ""] ?? "#94a3b8",
  }));
  const categoryData = data.by_category.map((c, i) => ({
    name: c.category ?? "uncategorized",
    value: c.count,
    color: CATEGORY_COLORS[i % CATEGORY_COLORS.length],
  }));
  const urgencyData = data.by_urgency.map((u, i) => ({
    name: u.urgency ?? "unknown",
    value: u.count,
    color: CATEGORY_COLORS[(i + 3) % CATEGORY_COLORS.length],
  }));
  const locationData = data.by_location.map((l, i) => ({
    name: l.location ?? "unknown",
    value: l.count,
    color: CATEGORY_COLORS[(i + 6) % CATEGORY_COLORS.length],
  }));

  return (
    <div>
      <PageHeader title="Analytics" description="Operational metrics computed from real issue records" />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <StatCard label="Total issues" value={data.total_issues} />
        <StatCard label="Open" value={data.open_issues} />
        <StatCard label="Resolved" value={data.resolved_issues} />
        <StatCard label="Resolution rate" value={`${(data.resolution_rate * 100).toFixed(1)}%`} />
        <StatCard label="Overdue" value={data.overdue_count} />
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Card>
          <CardHeader><CardTitle>Avg resolution time</CardTitle></CardHeader>
          <CardContent>
            <p className="text-2xl font-semibold">
              {data.avg_resolution_hours === null ? "—" : `${data.avg_resolution_hours.toFixed(1)}h`}
            </p>
            <p className="text-xs text-muted-foreground">Across resolved and closed issues</p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Closed issues</CardTitle></CardHeader>
          <CardContent><p className="text-2xl font-semibold">{data.closed_issues}</p></CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Duplicate reports</CardTitle></CardHeader>
          <CardContent>
            <p className="text-2xl font-semibold">{data.duplicates.total_reports}</p>
            <p className="text-xs text-muted-foreground">
              {data.duplicates.issues_with_multiple_reports} issues with multiple reports,{" "}
              {data.duplicates.average_reports_per_issue} reports/issue on average
            </p>
          </CardContent>
        </Card>
      </div>

      <div className="mt-6">
        <h2 className="mb-3 text-lg font-semibold">SLA & follow-up</h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <StatCard label="Avg first response" value={data.sla.avg_first_response_hours === null ? "—" : `${data.sla.avg_first_response_hours.toFixed(1)}h`} />
          <StatCard label="Response SLA compliance" value={data.sla.response_sla_compliance === null ? "—" : `${(data.sla.response_sla_compliance * 100).toFixed(0)}%`} />
          <StatCard label="Resolution SLA compliance" value={data.sla.resolution_sla_compliance === null ? "—" : `${(data.sla.resolution_sla_compliance * 100).toFixed(0)}%`} />
          <StatCard label="SLA breaches" value={data.sla.sla_breaches} />
          <StatCard label="Escalations" value={data.sla.escalations} />
        </div>

        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader><CardTitle>Overdue by priority</CardTitle></CardHeader>
            <CardContent>
              {data.sla.overdue_by_priority.length === 0 ? (
                <p className="py-4 text-center text-sm text-muted-foreground">No overdue issues.</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Priority</TableHead>
                      <TableHead className="text-right">Overdue</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.sla.overdue_by_priority.map((r) => (
                      <TableRow key={r.urgency}>
                        <TableCell className="capitalize">{r.urgency}</TableCell>
                        <TableCell className="text-right font-medium">{r.overdue}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle>Overdue by category</CardTitle></CardHeader>
            <CardContent>
              {data.sla.overdue_by_category.length === 0 ? (
                <p className="py-4 text-center text-sm text-muted-foreground">No overdue issues.</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Category</TableHead>
                      <TableHead className="text-right">Overdue</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.sla.overdue_by_category.map((r) => (
                      <TableRow key={r.category}>
                        <TableCell className="capitalize">{r.category || "uncategorized"}</TableCell>
                        <TableCell className="text-right font-medium">{r.overdue}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader><CardTitle>Admin workload</CardTitle>
              <CardDescription>Open issues per assigned admin</CardDescription>
            </CardHeader>
            <CardContent>
              {data.sla.admin_workload.length === 0 ? (
                <p className="py-4 text-center text-sm text-muted-foreground">No assignments yet.</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Admin</TableHead>
                      <TableHead className="text-right">Open issues</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.sla.admin_workload.map((r) => (
                      <TableRow key={r.admin_id}>
                        <TableCell>{r.email}</TableCell>
                        <TableCell className="text-right font-medium">{r.open_issues}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle>Follow-up notifications</CardTitle></CardHeader>
            <CardContent className="space-y-2 text-sm">
              <div className="flex justify-between"><span className="text-muted-foreground">Delivered</span><span>{data.sla.notification_stats.delivered}</span></div>
              <div className="flex justify-between"><span className="text-muted-foreground">Queued</span><span>{data.sla.notification_stats.queued}</span></div>
              <div className="flex justify-between"><span className="text-muted-foreground">Failed</span><span>{data.sla.notification_stats.failed}</span></div>
              <div className="flex justify-between"><span className="text-muted-foreground">Skipped (channel off)</span><span>{data.sla.notification_stats.skipped}</span></div>
              <div className="flex justify-between"><span className="text-muted-foreground">Skipped (no recipient)</span><span>{data.sla.notification_stats.skipped_unconfigured}</span></div>
            </CardContent>
          </Card>
        </div>
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Issues created per day</CardTitle>
            <CardDescription>Last 30 days</CardDescription>
          </CardHeader>
          <CardContent className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={daily} margin={{ top: 5, right: 10, left: -20, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="date" tick={{ fontSize: 11 }} tickFormatter={(v: string) => v.slice(5)} interval={4} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                <Tooltip />
                <Line type="monotone" dataKey="count" stroke="#2563eb" strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Issues by status</CardTitle></CardHeader>
          <CardContent className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={statusData} dataKey="value" nameKey="name" innerRadius={45} outerRadius={80} paddingAngle={2}>
                  {statusData.map((entry, i) => <Cell key={i} fill={entry.color} />)}
                </Pie>
                <Tooltip />
              </PieChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Issues by category</CardTitle></CardHeader>
          <CardContent className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={categoryData} margin={{ top: 5, right: 10, left: -25, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="name" tick={{ fontSize: 11 }} interval={0} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                <Tooltip />
                <Bar dataKey="value" radius={[4, 4, 0, 0]}>
                  {categoryData.map((entry, i) => <Cell key={i} fill={entry.color} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Issues by urgency</CardTitle></CardHeader>
          <CardContent className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={urgencyData} dataKey="value" nameKey="name" outerRadius={80} paddingAngle={2}>
                  {urgencyData.map((entry, i) => <Cell key={i} fill={entry.color} />)}
                </Pie>
                <Tooltip />
              </PieChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Top locations</CardTitle></CardHeader>
          <CardContent className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={locationData} layout="vertical" margin={{ top: 5, right: 10, left: 40, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11 }} />
                <YAxis type="category" dataKey="name" tick={{ fontSize: 11 }} width={120} />
                <Tooltip />
                <Bar dataKey="value" radius={[0, 4, 4, 0]}>
                  {locationData.map((entry, i) => <Cell key={i} fill={entry.color} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Weekly volume</CardTitle><CardDescription>Last 12 weeks</CardDescription></CardHeader>
          <CardContent className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.over_time.weekly} margin={{ top: 5, right: 10, left: -25, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="week" tick={{ fontSize: 11 }} interval={1} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                <Tooltip />
                <Bar dataKey="count" fill="#0ea5e9" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
