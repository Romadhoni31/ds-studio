from dataclasses import dataclass, asdict
from difflib import SequenceMatcher
import hashlib
import sqlite3


def normalize_sku(sku: str) -> str:
    return "".join((sku or "").strip().upper().split())


def compute_row_hash(sku: str, name: str, qty: float, cost: float | None, loc: str | None) -> str:
    payload = f"{sku}|{name.strip().lower()}|{qty:.4f}|{cost if cost is not None else ''}|{(loc or '').strip().lower()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass
class AuditFinding:
    sku: str
    kind: str
    severity: str
    base_qty: float | None
    target_qty: float | None
    delta_qty: float | None
    detail: str


def run_stock_diff(conn: sqlite3.Connection, base_id: int, target_id: int, cfg: dict) -> dict:
    conn.row_factory = sqlite3.Row
    base_rows = {
        r["sku"]: dict(r)
        for r in conn.execute("SELECT * FROM stock_snapshot_rows WHERE snapshot_id = ?", (base_id,))
    }
    target_rows = {
        r["sku"]: dict(r)
        for r in conn.execute("SELECT * FROM stock_snapshot_rows WHERE snapshot_id = ?", (target_id,))
    }

    all_skus = sorted(set(base_rows) | set(target_rows))
    findings: list[AuditFinding] = []
    counts = {"added": 0, "removed": 0, "changed": 0, "unchanged": 0}

    abs_flag = float(cfg.get("abs_qty_delta_flag", 50.0))
    pct_flag = float(cfg.get("pct_delta_flag", 0.35))
    cost_flag = float(cfg.get("cost_drift_flag", 0.15))

    for sku in all_skus:
        b = base_rows.get(sku)
        t = target_rows.get(sku)

        if b is None and t is not None:
            counts["added"] += 1
            findings.append(AuditFinding(sku, "added_in_target", "low", None, t["qty"], t["qty"], "SKU baru muncul"))
            continue

        if t is None and b is not None:
            counts["removed"] += 1
            sev = "high" if b["qty"] > 0 else "low"
            findings.append(AuditFinding(sku, "missing_in_target", sev, b["qty"], None, -b["qty"], "SKU hilang dari snapshot target"))
            continue

        b_qty, t_qty = float(b["qty"]), float(t["qty"])
        delta = t_qty - b_qty

        if t_qty < 0:
            findings.append(AuditFinding(sku, "negative_qty", "high", b_qty, t_qty, delta, "Stok negatif terdeteksi"))

        if b["row_hash"] == t["row_hash"]:
            counts["unchanged"] += 1
            continue

        counts["changed"] += 1
        base_ref = max(abs(b_qty), 1e-9)
        rel_change = abs(delta) / base_ref

        if abs(delta) >= abs_flag or (b_qty != 0 and rel_change >= pct_flag):
            findings.append(
                AuditFinding(
                    sku, "qty_jump", "medium", b_qty, t_qty, delta,
                    f"Perubahan qty {delta:+.2f} ({rel_change*100:.1f}%)"
                )
            )

        if b["unit_cost"] and t["unit_cost"]:
            cost_rel = abs(t["unit_cost"] - b["unit_cost"]) / max(abs(b["unit_cost"]), 1e-9)
            if cost_rel >= cost_flag:
                findings.append(
                    AuditFinding(
                        sku, "cost_drift", "high", b_qty, t_qty, delta,
                        f"Unit cost berubah {b['unit_cost']} -> {t['unit_cost']}"
                    )
                )

        sku_findings_before = len(findings)
        if delta == 0 and b["row_hash"] != t["row_hash"] and len(findings) == sku_findings_before:
            # Cek apakah sudah ada cost_drift/negative_qty untuk SKU ini di run_stock_diff
            has_other = any(f.sku == sku and f.kind != "silent_meta_change" for f in findings)
            if not has_other:
                findings.append(AuditFinding(sku, "silent_meta_change", "low", b_qty, t_qty, 0.0, "Qty sama, nama/lokasi/hash berubah"))

    return {
        "summary": {
            "base_id": base_id,
            "target_id": target_id,
            "total_skus": len(all_skus),
            **counts,
            "findings_total": len(findings),
        },
        "findings": [asdict(f) for f in findings],
    }


def find_near_duplicate_names(rows: list[tuple[str, str]], threshold: float = 0.86) -> list[dict]:
    buckets: dict[str, list[tuple[str, str]]] = {}
    for sku, name in rows:
        key = name.strip().lower()[:3]
        buckets.setdefault(key, []).append((sku, name))

    matches = []
    for group in buckets.values():
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                s1, n1 = group[i]
                s2, n2 = group[j]
                score = SequenceMatcher(None, n1.lower(), n2.lower()).ratio()
                if score >= threshold:
                    matches.append({"sku_a": s1, "name_a": n1, "sku_b": s2, "name_b": n2, "score": round(score, 3)})
    return matches
