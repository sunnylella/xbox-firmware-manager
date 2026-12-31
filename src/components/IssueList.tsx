import type { FirmwareIssue, IssueSeverity } from "../types";

const SEVERITY_COLORS: Record<IssueSeverity, { border: string; bg: string; label: string }> = {
  error: {
    border: "#e05252",
    bg: "rgba(224, 82, 82, 0.14)",
    label: "ISSUE",
  },
  warning: {
    border: "#e6a23c",
    bg: "rgba(230, 162, 60, 0.14)",
    label: "NOTICE",
  },
  info: {
    border: "#4fa3ff",
    bg: "rgba(79, 163, 255, 0.12)",
    label: "INFO",
  },
};

export function IssueList({ issues }: { issues: FirmwareIssue[] }) {
  if (!issues.length) {
    return null;
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "8px", marginTop: "6px" }}>
      {issues.map((issue) => {
        const style = SEVERITY_COLORS[issue.severity] || SEVERITY_COLORS.info;
        return (
          <div
            key={issue.code}
            style={{
              borderLeft: `3px solid ${style.border}`,
              backgroundColor: style.bg,
              borderRadius: "4px",
              padding: "8px 10px",
              fontSize: "12px",
              lineHeight: 1.35,
            }}
          >
            <div style={{ fontWeight: 700, marginBottom: "2px" }}>
              [{style.label}] {issue.title}
            </div>
            <div style={{ opacity: 0.9 }}>{issue.description}</div>
            {issue.recommendation && (
              <div style={{ opacity: 0.8, marginTop: "4px", fontStyle: "italic" }}>
                Next step: {issue.recommendation}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
