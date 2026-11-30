"use client";

import * as React from "react";
import Link from "next/link";
import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/error-state";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { StatusBadge, UrgencyBadge } from "@/components/status-badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fetchIssues, fetchSettings } from "@/lib/api";
import type { Issue, IssuesPage } from "@/lib/types";
import { timeAgo } from "@/lib/utils";

const PAGE_SIZE = 25;

export default function IssuesPage() {
  const [data, setData] = React.useState<IssuesPage | null>(null);
  const [settings, setSettings] = React.useState<{ categories: string[]; status_options: string[]; urgency_options: string[] } | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);

  const [search, setSearch] = React.useState("");
  const [status, setStatus] = React.useState<string>("");
  const [urgency, setUrgency] = React.useState<string>("");
  const [category, setCategory] = React.useState<string>("");
  const [sort, setSort] = React.useState("updated_at");
  const [order, setOrder] = React.useState<"asc" | "desc">("desc");
  const [page, setPage] = React.useState(1);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const pageData = await fetchIssues({
        search: search || undefined,
        status: status || undefined,
        urgency: urgency || undefined,
        category: category || undefined,
        sort,
        order,
        page,
        page_size: PAGE_SIZE,
      });
      setData(pageData);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load issues");
    } finally {
      setLoading(false);
    }
  }, [search, status, urgency, category, sort, order, page]);

  React.useEffect(() => {
    load();
  }, [load]);

  React.useEffect(() => {
    fetchSettings()
      .then((s) => setSettings({ categories: s.system.categories, status_options: s.system.status_options, urgency_options: s.system.urgency_options }))
      .catch(() => {});
  }, []);

  function resetToFirst(next: () => void) {
    setPage(1);
    next();
  }

  return (
    <div>
      <PageHeader title="Issues" description="Search, filter, and manage reported problems" />

      <Card>
        <CardContent className="p-4">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[220px] flex-1">
              <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input
                placeholder="Search title, description, or ID…"
                className="pl-8"
                value={search}
                onChange={(e) => resetToFirst(() => setSearch(e.target.value))}
              />
            </div>
            <Select value={status} onValueChange={(v) => resetToFirst(() => setStatus(v === "all" ? "" : v))}>
              <SelectTrigger className="w-[150px]"><SelectValue placeholder="Status" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All statuses</SelectItem>
                {(settings?.status_options ?? []).map((s) => (
                  <SelectItem key={s} value={s}>{s.replace("_", " ")}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={urgency} onValueChange={(v) => resetToFirst(() => setUrgency(v === "all" ? "" : v))}>
              <SelectTrigger className="w-[140px]"><SelectValue placeholder="Urgency" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All urgency</SelectItem>
                {(settings?.urgency_options ?? []).map((u) => (
                  <SelectItem key={u} value={u}>{u}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={category} onValueChange={(v) => resetToFirst(() => setCategory(v === "all" ? "" : v))}>
              <SelectTrigger className="w-[160px]"><SelectValue placeholder="Category" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All categories</SelectItem>
                {(settings?.categories ?? []).map((c) => (
                  <SelectItem key={c} value={c}>{c}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={sort} onValueChange={setSort}>
              <SelectTrigger className="w-[150px]"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="updated_at">Updated</SelectItem>
                <SelectItem value="created_at">Created</SelectItem>
                <SelectItem value="status">Status</SelectItem>
                <SelectItem value="title">Title</SelectItem>
              </SelectContent>
            </Select>
            <Button
              variant="outline"
              onClick={() => resetToFirst(() => setOrder(order === "desc" ? "asc" : "desc"))}
            >
              {order === "desc" ? "Newest first" : "Oldest first"}
            </Button>
          </div>
        </CardContent>
      </Card>

      <div className="mt-4">
        {loading && !data ? (
          <Card><CardContent className="space-y-3 p-4">
            {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-10" />)}
          </CardContent></Card>
        ) : error ? (
          <ErrorState message={error} onRetry={load} />
        ) : data && data.items.length === 0 ? (
          <EmptyState title="No issues found" description="Try adjusting the filters or search." />
        ) : data ? (
          <Card>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>ID</TableHead>
                    <TableHead>Title</TableHead>
                    <TableHead>Category</TableHead>
                    <TableHead>Location</TableHead>
                    <TableHead>Urgency</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Assignee</TableHead>
                    <TableHead className="text-right">Reports</TableHead>
                    <TableHead>Updated</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.items.map((issue: Issue) => (
                    <TableRow key={issue.id}>
                      <TableCell className="whitespace-nowrap font-medium">
                        <Link href={`/issues/${issue.id}`} className="hover:underline">{issue.ref_id}</Link>
                      </TableCell>
                      <TableCell className="max-w-[280px]">
                        <Link href={`/issues/${issue.id}`} className="hover:underline">
                          <span className="line-clamp-1">{issue.title ?? "Untitled"}</span>
                        </Link>
                      </TableCell>
                      <TableCell>{issue.category ?? "—"}</TableCell>
                      <TableCell className="max-w-[140px]"><span className="line-clamp-1">{issue.location ?? "—"}</span></TableCell>
                      <TableCell><UrgencyBadge urgency={issue.urgency} /></TableCell>
                      <TableCell><StatusBadge status={issue.status} /></TableCell>
                      <TableCell>{issue.assignee?.name ?? issue.assignee?.email ?? "—"}</TableCell>
                      <TableCell className="text-right">{issue.report_count}</TableCell>
                      <TableCell className="whitespace-nowrap">{timeAgo(issue.updated_at)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        ) : null}
      </div>

      {data && data.pages > 1 && (
        <div className="mt-4 flex items-center justify-between">
          <p className="text-sm text-muted-foreground">
            Page {data.page} of {data.pages} · {data.total} issues
          </p>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              <ChevronLeft className="h-4 w-4" /> Previous
            </Button>
            <Button variant="outline" size="sm" disabled={page >= data.pages} onClick={() => setPage((p) => p + 1)}>
              Next <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
