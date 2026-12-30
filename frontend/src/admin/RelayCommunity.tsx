import { useEffect, useState, type ReactNode } from "react"
import { useAdminCopy } from "./admin-copy"

type CommunityCredential = "valid" | "expiring" | "expired" | "invalid" | "missing" | "unavailable"
type CommunityStatus = CommunityCredential | "rejected" | "stale" | "disabled" | "unknown"

export type CommunitySession = {
  status: CommunityStatus
  observed_at: string
  expires_at?: number
  relationship_check: "confirmed" | "rejected" | "unavailable" | "unchecked" | "unknown"
  relationship_checked_at?: string
  last_confirmed_at?: string
  fresh_until: string | null
  relationship_fresh_until: string | null
  reason?: "account_mismatch" | "invalid_format" | "invalid_audience"
  renewal_mode: "manual" | "automatic"
  renewal_status?: "failed" | "refresh_expired" | "refresh_rejected" | "reauthorization_required"
  last_renewal_attempt_at?: string
  last_renewal_success_at?: string
  next_renewal_at?: string
  requires_manual_authorization: boolean
  expiry_inferred: boolean
}

const statusLabels = {
  valid: "Valid",
  expiring: "Expiring soon",
  expired: "Session expired",
  invalid: "Invalid cookie",
  missing: "Cookie missing",
  unavailable: "Unavailable",
  rejected: "Rejected by Steam",
  stale: "Stale data",
  disabled: "Disabled",
  unknown: "Unknown",
}

const relationshipLabels = {
  confirmed: "Confirmed",
  rejected: "Rejected",
  unavailable: "Unavailable",
  unchecked: "Not checked",
  unknown: "Unknown",
}

const reasons = {
  account_mismatch: "Different Steam account",
  invalid_format: "Invalid cookie format",
  invalid_audience: "Cookie for a different service",
  failed: "Renewal failed",
  refresh_expired: "Refresh token expired",
  refresh_rejected: "Refresh token rejected",
  reauthorization_required: "Sign-in required",
}

function countdown(seconds: number) {
  return [Math.floor(seconds / 3600), Math.floor((seconds % 3600) / 60), seconds % 60]
    .map((part) => String(part).padStart(2, "0"))
    .join(":")
}

export default function RelayCommunity({
  session,
  disabled,
  date,
  children,
}: {
  session?: CommunitySession | null
  disabled: boolean
  date: (value?: string | null) => ReactNode
  children?: ReactNode
}) {
  const { copy } = useAdminCopy()
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!session || disabled) return
    const clock = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(clock)
  }, [session, disabled])

  const fresh = Date.parse(session?.fresh_until ?? "") >= now
  const checked = fresh && Date.parse(session?.relationship_fresh_until ?? "") >= now
  const end = session?.expires_at == null ? null : new Date(session.expires_at * 1000)
  const remaining = end === null ? null : Math.max(0, Math.ceil((end.getTime() - now) / 1000))
  const relationship =
    checked || (fresh && session?.relationship_check === "unchecked")
      ? (session?.relationship_check ?? "unknown")
      : "unknown"
  let status: CommunityStatus = session?.status ?? "unknown"
  if (disabled) status = "disabled"
  else if (remaining === 0 || status === "expired") status = "expired"
  else if (session && !fresh) status = "stale"
  else if (status === "valid" || status === "expiring" || (status === "rejected" && !checked))
    status = remaining !== null && remaining <= 86400 ? "expiring" : "valid"

  const action =
    ["invalid", "missing", "expired", "rejected"].includes(status) ||
    (!disabled && fresh && session?.requires_manual_authorization)
  const inferred =
    status === "expired" && (session?.status !== "expired" || session.expiry_inferred)
  let tone = "warn"
  if (status === "expired" || status === "rejected") tone = "error"
  else if (["stale", "unknown", "disabled"].includes(status)) tone = "muted"
  else if (
    status === "valid" &&
    relationship === "confirmed" &&
    !action &&
    !session?.renewal_status
  )
    tone = "ok"

  const rows: Array<[string, ReactNode]> = [
    [
      "Authorization",
      <strong data-tone={tone}>
        {copy(statusLabels[status])}
        {inferred && " " + copy("by cookie expiry")}
      </strong>,
    ],
  ]
  if (session && !disabled) {
    const automatic = session.renewal_mode === "automatic"
    rows.push(
      ["Friendship check", copy(relationshipLabels[relationship])],
      ["Session observed at", date(session.observed_at)],
      ["Checked at", date(session.relationship_checked_at)],
      ["Last confirmed", date(session.last_confirmed_at)],
      ["Renewal mode", copy(automatic ? "Automatic" : "Manual")],
      ["Expires at", date(end?.toISOString())],
      ["Time remaining", remaining === null ? copy("Unknown") : countdown(remaining)],
      ["Last renewal attempt", date(session.last_renewal_attempt_at)],
      ["Last successful renewal", date(session.last_renewal_success_at)],
      ["Next attempt", automatic ? date(session.next_renewal_at) : copy("Unscheduled")],
    )
    const reason = session.reason ?? session.renewal_status
    if (fresh && reason && Object.prototype.hasOwnProperty.call(reasons, reason))
      rows.push(["Reason", copy(reasons[reason])])
  }

  return (
    <section className="dc-relay-community" aria-label="Steam Community">
      <h4>Steam Community</h4>
      <dl className="dc-relay-facts">
        {rows.map(([label, value]) => (
          <div className="dc-admin-kv" key={label}>
            <dt>{copy(label)}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {action && <p>{copy("Manual authorization on MCG is required.")}</p>}
      {!disabled && children}
    </section>
  )
}
