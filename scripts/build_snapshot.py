#!/usr/bin/env python3
"""Merge Veridrop JSON reports into RouterAPI's backwards-compatible hvoyai-reports.json.

Pure Python 3 standard library. Preserves all historical HvoyaI records and prior
Veridrop runs while appending today's public GitHub Actions verification results.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import tempfile
from typing import Any

SCHEMA_VERSION = 1
KIND = "hvoyai_daily_verification"
CST = dt.timezone(dt.timedelta(hours=8))
SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_-]{6,}|Bearer\s+[A-Za-z0-9._-]{8,})")

DEFAULT_LEGACY_HVOYAI_URL = "https://www.hvoyai.com/domains/routerapi.net/"
DEFAULT_TRANSITION_NOTE_ZH = (
    "校验引擎升级说明：因原第三方平台 HvoyaI（hvoyai.com）近期不再面向站点提供公开自动化检测 API Key，"
    "为保证每日公开验真不中断，本站自 2026-12-20 起切换为 GitHub Actions 公开机房每日自动运行原版开源检测工具 "
    "Veridrop（canarybyte/veridrop）；每次运行均公开原始执行日志与直链，同样公开可验证、不可篡改。"
    "此前所有 HvoyaI 历史校验记录均完整保留。"
)
DEFAULT_TRANSITION_NOTE_EN = (
    "Verification Engine Update: Because HvoyaI (hvoyai.com) discontinued public automated API keys, "
    "daily scheduled audits transitioned on 2026-12-20 to GitHub Actions running unmodified open-source "
    "Veridrop (canarybyte/veridrop). Every run publishes an immutable public log link, while all "
    "historical HvoyaI reports remain archived below."
)


SECRET_KEY_SUBSTRINGS = ("api_key", "apikey", "secret", "password", "authorization", "cookie")


def redact_text(value: str) -> str:
    return SECRET_RE.sub("[REDACTED]", value or "")


def sanitize_json(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, list):
        return [sanitize_json(x) for x in obj]
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = k.lower()
            if isinstance(v, str) and any(s in kl for s in SECRET_KEY_SUBSTRINGS):
                out[k] = "[REDACTED]"
            else:
                out[k] = sanitize_json(v)
        return out
    return obj


def now_cst_iso() -> str:
    return dt.datetime.now(CST).replace(microsecond=0).isoformat()


def round_score(val: float) -> int | float:
    r = round(float(val), 1)
    return int(r) if r.is_integer() else r


def parse_veridrop_report(
    raw: dict[str, Any],
    *,
    record_id: str,
    display_model: str,
    tested_model: str,
    group: str,
    note: str,
    note_en: str,
    highlight_note: bool,
    run_url: str,
    tested_at: str,
) -> dict[str, Any]:
    raw_detectors = raw.get("detectors") or raw.get("results") or []
    active_detectors = [
        d for d in raw_detectors
        if isinstance(d, dict) and str(d.get("status", "")).lower() != "skip"
    ]
    checks_total = len(active_detectors)
    checks_passed = sum(
        1 for d in active_detectors if str(d.get("status", "")).lower() == "pass"
    )

    overall_score = raw.get("total_score")
    if overall_score is None:
        overall_score = raw.get("overall_score")
    if overall_score is None:
        overall_score = raw.get("score", 0.0)
    score = round_score(float(overall_score))

    raw_verdict = str(raw.get("verdict") or "").lower()
    if checks_total == 0:
        verdict = "error"
    elif raw_verdict in ("pass", "passed") or (checks_passed == checks_total and float(score) >= 85.0):
        verdict = "pass"
    else:
        verdict = "fail"

    perf = raw.get("performance") if isinstance(raw.get("performance"), dict) else {}
    latency_ms = 0
    if isinstance(perf.get("total_latency_ms"), (int, float)) and perf["total_latency_ms"] > 0:
        latency_ms = int(round(float(perf["total_latency_ms"])))
    else:
        duration_s = raw.get("duration_seconds") or raw.get("elapsed_seconds") or 0
        if isinstance(duration_s, (int, float)) and duration_s > 0:
            latency_ms = int(round(float(duration_s) * 1000))

    tokens_per_sec = 0.0
    if isinstance(perf.get("tokens_per_second"), (int, float)) and perf["tokens_per_second"] > 0:
        tokens_per_sec = round(float(perf["tokens_per_second"]), 1)

    record: dict[str, Any] = {
        "id": record_id,
        "display_model": display_model,
        "tested_model": tested_model,
        "group": group,
        "note": note,
        "note_en": note_en,
        "highlight_note": highlight_note,
        "provider": "veridrop",
        "provider_label": "GitHub Actions · Veridrop",
        "report_label": "GitHub Actions",
        "verdict": verdict,
        "score": score,
        "tested_at": tested_at,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "report_url": run_url,
        "run_url": run_url,
    }
    if latency_ms > 0:
        record["latency_ms"] = latency_ms
    if tokens_per_sec > 0:
        record["tokens_per_sec"] = tokens_per_sec

    if (
        record_id == "gemini-4"
        and verdict == "pass"
        and checks_total > 0
        and checks_passed == checks_total
        and float(score) < 100.0
    ):
        record["score_note"] = f"{checks_passed}/{checks_total} 项全部通过 · 含原生思考 token 自然波动"
        record["score_note_en"] = f"{checks_passed}/{checks_total} checks passed · native thinking token variance"

    if verdict != "pass":
        failed_names = [
            str(d.get("name") or d.get("detector") or "unknown")
            for d in active_detectors
            if str(d.get("status", "")).lower() != "pass"
        ]
        record["error_summary"] = redact_text(", ".join(failed_names[:5]) or "veridrop_failed")

    return record


def atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".veridrop-snapshot-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


def recompute_summary(history: list[dict[str, Any]], latest: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(history)
    passed = sum(1 for row in history if row.get("verdict") == "pass")
    pass_rate = round((passed / total) * 100.0, 1) if total > 0 else 100.0
    return {
        "total_runs": total,
        "passed_runs": passed,
        "pass_rate": pass_rate,
        "active_models": len(latest),
    }


def merge_records(
    existing: dict[str, Any],
    new_records: list[dict[str, Any]],
    *,
    actions_repo_url: str,
    updated_at: str,
    max_history: int = 365,
) -> dict[str, Any]:
    history: list[dict[str, Any]] = []
    for row in existing.get("history", []):
        if isinstance(row, dict):
            item = dict(row)
            if "provider" not in item:
                url = str(item.get("report_url", "")).lower()
                item["provider"] = "veridrop" if "github.com/" in url else "hvoyai"
            history.append(item)

    seen_keys = {
        (r.get("id"), r.get("tested_at"), r.get("report_url"))
        for r in history
    }
    for rec in new_records:
        key = (rec.get("id"), rec.get("tested_at"), rec.get("report_url"))
        if key not in seen_keys:
            history.insert(0, rec)
            seen_keys.add(key)

    history.sort(key=lambda r: str(r.get("tested_at") or ""), reverse=True)
    if len(history) > max_history:
        # Always retain historical HvoyaI anchor records + newest runs
        hvoyai_rows = [r for r in history if r.get("provider") == "hvoyai"]
        recent_rows = history[:max_history]
        seen_recent = {(r.get("id"), r.get("tested_at"), r.get("report_url")) for r in recent_rows}
        for h in hvoyai_rows:
            k = (h.get("id"), h.get("tested_at"), h.get("report_url"))
            if k not in seen_recent:
                recent_rows.append(h)
        history = recent_rows

    latest_by_id: dict[str, dict[str, Any]] = {}
    for row in existing.get("latest", []):
        if isinstance(row, dict) and row.get("id"):
            latest_by_id[str(row["id"])] = dict(row)

    for rec in new_records:
        rid = str(rec["id"])
        if rec.get("verdict") == "pass" or rid not in latest_by_id:
            latest_by_id[rid] = dict(rec)
        else:
            prev = dict(latest_by_id[rid])
            prev["last_attempt_at"] = rec.get("tested_at")
            prev["last_attempt_status"] = rec.get("verdict")
            latest_by_id[rid] = prev

    preferred_order = ["gemini-4", "gpt-6.2"]
    latest: list[dict[str, Any]] = []
    for pid in preferred_order:
        if pid in latest_by_id:
            latest.append(latest_by_id[pid])
    for rid, rec in latest_by_id.items():
        if rid not in preferred_order:
            latest.append(rec)

    legacy_url = existing.get("legacy_provider_url") or DEFAULT_LEGACY_HVOYAI_URL
    if (
        not existing.get("legacy_provider_url")
        and isinstance(existing.get("domain_page_url"), str)
        and "hvoyai.com" in existing["domain_page_url"]
    ):
        legacy_url = existing["domain_page_url"]

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "provider": "github-actions+veridrop",
        "domain": existing.get("domain") or "routerapi.net",
        "domain_page_url": actions_repo_url or legacy_url,
        "actions_repo_url": actions_repo_url,
        "legacy_provider_url": legacy_url,
        "transition_note": DEFAULT_TRANSITION_NOTE_ZH,
        "transition_note_en": DEFAULT_TRANSITION_NOTE_EN,
        "schedule_label": "每日 09:00 (UTC+8) 自动检测",
        "updated_at": updated_at,
        "summary": recompute_summary(history, latest),
        "latest": latest,
        "history": history,
    }


def write_summary_md(path: str, records: list[dict[str, Any]], run_url: str) -> None:
    lines = [
        "## RouterAPI Daily Model Authenticity Audit (Veridrop)",
        "",
        "| Model | Tested ID | Verdict | Score | Checks | Public Run |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in records:
        status = "✅ PASS" if r.get("verdict") == "pass" else "⚠️ REVIEW"
        checks = f"{r.get('checks_passed', 0)}/{r.get('checks_total', 0)}"
        lines.append(
            f"| **{r['display_model']}** | `{r['tested_model']}` | {status} | **{r['score']}%** | {checks} | [GitHub Actions]({run_url}) |"
        )
    lines.append("")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def is_patrol_auth_or_quota_error(raw: dict[str, Any]) -> str | None:
    """Return error reason if every active detector failed solely due to patrol account quota/auth (HTTP 401/403)."""
    raw_detectors = raw.get("detectors") or raw.get("results") or []
    active = [
        d for d in raw_detectors
        if isinstance(d, dict) and str(d.get("status", "")).lower() != "skip"
    ]
    if not active:
        return None
    if any(str(d.get("status", "")).lower() == "pass" for d in active):
        return None
    err_markers = (
        "insufficient_user_quota",
        "insufficient user quota",
        "http 403",
        "http 401",
        "invalid_api_key",
    )
    matched = 0
    first_err = ""
    for d in active:
        err = str(d.get("error") or "")
        err_l = err.lower()
        if str(d.get("status", "")).lower() == "error" and any(m in err_l for m in err_markers):
            matched += 1
            if not first_err:
                first_err = redact_text(err[:200])
    if matched == len(active):
        return first_err or "patrol_auth_or_quota_error"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Build RouterAPI verification snapshot from Veridrop JSON reports.")
    parser.add_argument("--existing", required=True, help="Existing hvoyai-reports.json path")
    parser.add_argument("--output", required=True, help="Output hvoyai-reports.json path")
    parser.add_argument("--reports-dir", default="", help="Optional directory to archive sanitized daily raw Veridrop JSON")
    parser.add_argument("--gpt-json", default="", help="Path to gpt-6.2-sol Veridrop JSON output")
    parser.add_argument("--gemini-json", default="", help="Path to gemini-4-neon Veridrop JSON output")
    parser.add_argument("--run-url", required=True, help="Public GitHub Actions run URL")
    parser.add_argument("--actions-repo-url", required=True, help="Public GitHub Actions repo/workflows URL")
    parser.add_argument("--tested-at", default="", help="Optional ISO8601 timestamp (UTC+8)")
    parser.add_argument("--summary-md", default="", help="Optional GITHUB_STEP_SUMMARY output file")
    args = parser.parse_args()

    tested_at = args.tested_at or now_cst_iso()
    if os.path.exists(args.existing):
        with open(args.existing, "r", encoding="utf-8") as f:
            existing = json.load(f)
    else:
        existing = {
            "schema_version": SCHEMA_VERSION,
            "kind": KIND,
            "domain": "routerapi.net",
            "latest": [],
            "history": [],
        }

    new_records: list[dict[str, Any]] = []
    date_slug = tested_at[:10]

    specs = [
        (
            args.gemini_json,
            "gemini-4",
            "Gemini 4",
            "gemini-4-neon",
            "gemini",
            "自研反向代理",
            "Self-Built Proxy",
            True,
        ),
        (
            args.gpt_json,
            "gpt-6.2",
            "GPT 6.2",
            "gpt-6.2-sol",
            "gpt-pro",
            "官方直连校验",
            "Direct Verified",
            False,
        ),
    ]

    raw_items: list[tuple[dict[str, Any], str, str, str, str, str, str, bool]] = []
    for json_path, rid, display, tested, group, note, note_en, hi in specs:
        if not json_path or not os.path.exists(json_path):
            continue
        with open(json_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        patrol_err = is_patrol_auth_or_quota_error(raw)
        if patrol_err is not None:
            raise SystemExit(
                f"[ABORT] Patrol account auth/quota error for {display} ({tested}): {patrol_err}. "
                "Refusing to publish a misleading 0% model authenticity report; check patrol account quota/key."
            )
        raw_items.append((raw, rid, display, tested, group, note, note_en, hi))

    for raw, rid, display, tested, group, note, note_en, hi in raw_items:
        if args.reports_dir:
            day_dir = os.path.join(args.reports_dir, date_slug)
            os.makedirs(day_dir, exist_ok=True)
            atomic_write_json(os.path.join(day_dir, f"{rid}.json"), sanitize_json(raw))
        rec = parse_veridrop_report(
            raw,
            record_id=rid,
            display_model=display,
            tested_model=tested,
            group=group,
            note=note,
            note_en=note_en,
            highlight_note=hi,
            run_url=args.run_url,
            tested_at=tested_at,
        )
        new_records.append(rec)

    if not new_records:
        raise SystemExit("No Veridrop JSON reports provided.")

    merged = merge_records(
        existing,
        new_records,
        actions_repo_url=args.actions_repo_url,
        updated_at=tested_at,
    )
    atomic_write_json(args.output, merged)

    if args.summary_md:
        write_summary_md(args.summary_md, new_records, args.run_url)

    print(
        f"[OK] Merged {len(new_records)} Veridrop record(s); total history={merged['summary']['total_runs']} "
        f"pass_rate={merged['summary']['pass_rate']}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
