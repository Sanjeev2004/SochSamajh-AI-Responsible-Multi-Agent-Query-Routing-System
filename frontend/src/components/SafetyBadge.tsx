import type { Domain, RiskLevel } from "../types";
interface Props { label: string; tone: "neutral" | "warning" | "danger" | "success"; }
export function SafetyBadge({ label, tone }: Props) {
    return <span className={`badge ${tone}`}>{label}</span>;
}
export function domainToTone(_domain: Domain) { return "neutral" as const; }
export function riskToTone(risk: RiskLevel) {
    return risk === "high" ? "danger" : risk === "medium" ? "warning" : "neutral";
}
