"use client";

import { Badge } from "@/components/ui/badge";
import type { IssueStatusValue, Urgency } from "@/lib/types";

const STATUS_META: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "success" | "warning" | "info" | "muted" }> = {
  new: { label: "New", variant: "info" },
  assigned: { label: "Assigned", variant: "warning" },
  in_progress: { label: "In Progress", variant: "default" },
  waiting: { label: "Waiting", variant: "muted" },
  resolved: { label: "Resolved", variant: "success" },
  closed: { label: "Closed", variant: "secondary" },
};

const URGENCY_META: Record<string, { label: string; variant: "default" | "secondary" | "destructive" | "success" | "warning" | "info" | "muted" }> = {
  low: { label: "Low", variant: "secondary" },
  medium: { label: "Medium", variant: "info" },
  high: { label: "High", variant: "warning" },
  critical: { label: "Critical", variant: "destructive" },
  unknown: { label: "Unknown", variant: "muted" },
};

export function StatusBadge({ status }: { status: string }) {
  const meta = STATUS_META[status] ?? { label: status, variant: "muted" as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function UrgencyBadge({ urgency }: { urgency: string | null }) {
  const value = urgency ?? "unknown";
  const meta = URGENCY_META[value] ?? { label: value, variant: "muted" as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function statusLabel(status: string): string {
  return STATUS_META[status]?.label ?? status;
}

export function urgencyLabel(urgency: string | null): string {
  const value = urgency ?? "unknown";
  return URGENCY_META[value]?.label ?? value;
}

export type { IssueStatusValue, Urgency };
